// Optional headless Vulkan compute backend. Called serially by a viewer worker.
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <vulkan/vulkan.h>

static const uint32_t shader[] =
#include "sphere_shader.inc"
;

typedef struct {
    VkBuffer buffer;
    VkDeviceMemory memory;
} Buffer;

typedef struct {
    int32_t source[2], size[2];
    float yaw, pitch_cos, pitch_sin, focal;
} Camera;

typedef struct {
    VkInstance instance;
    VkPhysicalDevice gpu;
    VkDevice device;
    VkQueue queue;
    VkCommandPool commands;
    VkCommandBuffer cmd;
    VkDescriptorSetLayout bindings;
    VkDescriptorPool pool;
    VkDescriptorSet set;
    VkPipelineLayout layout;
    VkPipeline pipeline;
    VkShaderModule module;
    Buffer panorama, frame;
    void *mapped;
    Camera camera;
} Renderer;

// Reuse the readback buffer for the initial upload. Both the largest panorama
// (4096 x 2048) and the largest output (3840 x 2160) fit in this allocation.
#define CAPACITY (4096u * 2048u * 4u)
#define CHECK(call) do { if ((call) != VK_SUCCESS) return 0; } while (0)

static void release_buffer(VkDevice device, Buffer *b) {
    vkDestroyBuffer(device, b->buffer, NULL);
    vkFreeMemory(device, b->memory, NULL);
}

void sphere_destroy(Renderer *r) {
    if (!r) return;
    VkDevice d = r->device;
    if (d) {
        vkDeviceWaitIdle(d);
        vkDestroyCommandPool(d, r->commands, NULL);
        vkDestroyPipeline(d, r->pipeline, NULL);
        vkDestroyShaderModule(d, r->module, NULL);
        vkDestroyPipelineLayout(d, r->layout, NULL);
        vkDestroyDescriptorPool(d, r->pool, NULL);
        vkDestroyDescriptorSetLayout(d, r->bindings, NULL);
        if (r->mapped) vkUnmapMemory(d, r->frame.memory);
        release_buffer(d, &r->frame);
        release_buffer(d, &r->panorama);
        vkDestroyDevice(d, NULL);
    }
    if (r->instance) vkDestroyInstance(r->instance, NULL);
    free(r);
}

static int allocate(Renderer *r, Buffer *b, uint32_t bytes, VkBufferUsageFlags usage,
                    VkMemoryPropertyFlags flags) {
    VkBufferCreateInfo info = {.sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO,
        .size = bytes, .usage = VK_BUFFER_USAGE_STORAGE_BUFFER_BIT | usage};
    CHECK(vkCreateBuffer(r->device, &info, NULL, &b->buffer));
    VkMemoryRequirements req;
    VkPhysicalDeviceMemoryProperties props;
    vkGetBufferMemoryRequirements(r->device, b->buffer, &req);
    vkGetPhysicalDeviceMemoryProperties(r->gpu, &props);
    uint32_t type = UINT32_MAX;
    for (uint32_t i = 0; i < props.memoryTypeCount; ++i) {
        if (!(req.memoryTypeBits & (1u << i)) || (props.memoryTypes[i].propertyFlags & flags) != flags)
            continue;
        type = i;
        // Prefer cached host memory: Cairo consumes every output pixel.
        if (!(flags & VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT) ||
            (props.memoryTypes[i].propertyFlags & VK_MEMORY_PROPERTY_HOST_CACHED_BIT)) break;
    }
    if (type == UINT32_MAX) return 0;
    VkMemoryAllocateInfo mem = {.sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO,
        .allocationSize = req.size, .memoryTypeIndex = type};
    CHECK(vkAllocateMemory(r->device, &mem, NULL, &b->memory));
    CHECK(vkBindBufferMemory(r->device, b->buffer, b->memory, 0));
    return 1;
}

static int begin(Renderer *r) {
    CHECK(vkResetCommandPool(r->device, r->commands, 0));
    VkCommandBufferBeginInfo info = {.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO,
        .flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT};
    CHECK(vkBeginCommandBuffer(r->cmd, &info));
    return 1;
}

static int submit(Renderer *r, VkPipelineStageFlags src, VkAccessFlags writes,
                  VkPipelineStageFlags dst, VkAccessFlags reads) {
    VkMemoryBarrier barrier = {.sType = VK_STRUCTURE_TYPE_MEMORY_BARRIER,
        .srcAccessMask = writes, .dstAccessMask = reads};
    vkCmdPipelineBarrier(r->cmd, src, dst, 0, 1, &barrier, 0, NULL, 0, NULL);
    CHECK(vkEndCommandBuffer(r->cmd));
    VkSubmitInfo info = {.sType = VK_STRUCTURE_TYPE_SUBMIT_INFO,
        .commandBufferCount = 1, .pCommandBuffers = &r->cmd};
    CHECK(vkQueueSubmit(r->queue, 1, &info, VK_NULL_HANDLE));
    CHECK(vkQueueWaitIdle(r->queue));
    return 1;
}

static int init(Renderer *r, int allow_cpu, const void *pixels, uint32_t bytes) {
    VkInstanceCreateInfo instance = {.sType = VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO};
    CHECK(vkCreateInstance(&instance, NULL, &r->instance));
    VkPhysicalDevice devices[16];
    uint32_t count = 16, family = 0;
    CHECK(vkEnumeratePhysicalDevices(r->instance, &count, devices));
    for (uint32_t i = 0; i < count && !r->gpu; ++i) {
        VkPhysicalDeviceProperties props;
        vkGetPhysicalDeviceProperties(devices[i], &props);
        if (!allow_cpu && props.deviceType == VK_PHYSICAL_DEVICE_TYPE_CPU) continue;
        if (props.limits.maxStorageBufferRange < CAPACITY) continue;
        VkQueueFamilyProperties queues[32];
        uint32_t n = 32;
        vkGetPhysicalDeviceQueueFamilyProperties(devices[i], &n, queues);
        for (uint32_t q = 0; q < n; ++q) {
            if (queues[q].queueFlags & VK_QUEUE_COMPUTE_BIT) {
                r->gpu = devices[i];
                family = q;
                break;
            }
        }
    }
    if (!r->gpu) return 0;
    float priority = 1;
    VkDeviceQueueCreateInfo queue = {.sType = VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO,
        .queueFamilyIndex = family, .queueCount = 1, .pQueuePriorities = &priority};
    VkDeviceCreateInfo device = {.sType = VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO,
        .queueCreateInfoCount = 1, .pQueueCreateInfos = &queue};
    CHECK(vkCreateDevice(r->gpu, &device, NULL, &r->device));
    VkDevice d = r->device;
    vkGetDeviceQueue(d, family, 0, &r->queue);
    VkCommandPoolCreateInfo commands = {.sType = VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO,
        .queueFamilyIndex = family};
    CHECK(vkCreateCommandPool(d, &commands, NULL, &r->commands));
    VkCommandBufferAllocateInfo cmd = {.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO,
        .commandPool = r->commands, .level = VK_COMMAND_BUFFER_LEVEL_PRIMARY, .commandBufferCount = 1};
    CHECK(vkAllocateCommandBuffers(d, &cmd, &r->cmd));
    if (!allocate(r, &r->panorama, bytes, VK_BUFFER_USAGE_TRANSFER_DST_BIT,
                  VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT)) return 0;
    if (!allocate(r, &r->frame, CAPACITY, VK_BUFFER_USAGE_TRANSFER_SRC_BIT,
                  VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT)) return 0;
    CHECK(vkMapMemory(d, r->frame.memory, 0, CAPACITY, 0, &r->mapped));
    memcpy(r->mapped, pixels, bytes);
    if (!begin(r)) return 0;
    VkBufferCopy copy = {.size = bytes};
    vkCmdCopyBuffer(r->cmd, r->frame.buffer, r->panorama.buffer, 1, &copy);
    if (!submit(r, VK_PIPELINE_STAGE_TRANSFER_BIT, VK_ACCESS_TRANSFER_WRITE_BIT,
                VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, VK_ACCESS_SHADER_READ_BIT)) return 0;

    VkDescriptorType type = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;
    VkDescriptorSetLayoutBinding bindings[2] = {
        {0, type, 1, VK_SHADER_STAGE_COMPUTE_BIT, NULL},
        {1, type, 1, VK_SHADER_STAGE_COMPUTE_BIT, NULL}};
    VkDescriptorSetLayoutCreateInfo set_layout = {.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO,
        .bindingCount = 2, .pBindings = bindings};
    CHECK(vkCreateDescriptorSetLayout(d, &set_layout, NULL, &r->bindings));
    VkDescriptorPoolSize size = {type, 2};
    VkDescriptorPoolCreateInfo pool = {.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO,
        .maxSets = 1, .poolSizeCount = 1, .pPoolSizes = &size};
    CHECK(vkCreateDescriptorPool(d, &pool, NULL, &r->pool));
    VkDescriptorSetAllocateInfo set = {.sType = VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO,
        .descriptorPool = r->pool, .descriptorSetCount = 1, .pSetLayouts = &r->bindings};
    CHECK(vkAllocateDescriptorSets(d, &set, &r->set));
    VkDescriptorBufferInfo buffers[2] = {{r->panorama.buffer, 0, bytes}, {r->frame.buffer, 0, CAPACITY}};
    for (uint32_t i = 0; i < 2; ++i) {
        VkWriteDescriptorSet write = {.sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET,
            .dstSet = r->set, .dstBinding = i, .descriptorCount = 1,
            .descriptorType = type, .pBufferInfo = &buffers[i]};
        vkUpdateDescriptorSets(d, 1, &write, 0, NULL);
    }
    VkPushConstantRange range = {VK_SHADER_STAGE_COMPUTE_BIT, 0, sizeof(Camera)};
    VkPipelineLayoutCreateInfo layout = {.sType = VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO,
        .setLayoutCount = 1, .pSetLayouts = &r->bindings, .pushConstantRangeCount = 1, .pPushConstantRanges = &range};
    CHECK(vkCreatePipelineLayout(d, &layout, NULL, &r->layout));
    VkShaderModuleCreateInfo module = {.sType = VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO,
        .codeSize = sizeof(shader), .pCode = shader};
    CHECK(vkCreateShaderModule(d, &module, NULL, &r->module));
    VkComputePipelineCreateInfo pipeline = {.sType = VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO,
        .layout = r->layout, .stage = {.sType = VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO,
        .stage = VK_SHADER_STAGE_COMPUTE_BIT, .module = r->module, .pName = "main"}};
    CHECK(vkCreateComputePipelines(d, VK_NULL_HANDLE, 1, &pipeline, NULL, &r->pipeline));
    return 1;
}

Renderer *sphere_create(int width, int height, const void *pixels, size_t bytes, int allow_cpu) {
    if (!pixels || width < 1 || height < 1 || width > 4096 || height > 2048 ||
        bytes != (size_t)width * height * 4) return NULL;
    Renderer *r = calloc(1, sizeof(*r));
    if (!r || !init(r, allow_cpu, pixels, bytes)) {
        sphere_destroy(r);
        return NULL;
    }
    r->camera.source[0] = width;
    r->camera.source[1] = height;
    return r;
}

const void *sphere_render(Renderer *r, int w, int h, float yaw, float c, float s, float focal) {
    if (!r || w < 1 || h < 1 || (uint64_t)w * h > CAPACITY / 4 || !begin(r)) return NULL;
    r->camera.size[0] = w;
    r->camera.size[1] = h;
    r->camera.yaw = yaw;
    r->camera.pitch_cos = c;
    r->camera.pitch_sin = s;
    r->camera.focal = focal;
    vkCmdBindPipeline(r->cmd, VK_PIPELINE_BIND_POINT_COMPUTE, r->pipeline);
    vkCmdBindDescriptorSets(r->cmd, VK_PIPELINE_BIND_POINT_COMPUTE, r->layout, 0, 1, &r->set, 0, NULL);
    vkCmdPushConstants(r->cmd, r->layout, VK_SHADER_STAGE_COMPUTE_BIT, 0, sizeof(Camera), &r->camera);
    vkCmdDispatch(r->cmd, (w + 7) / 8, (h + 7) / 8, 1);
    if (!submit(r, VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, VK_ACCESS_SHADER_WRITE_BIT,
                VK_PIPELINE_STAGE_HOST_BIT, VK_ACCESS_HOST_READ_BIT)) return NULL;
    return r->mapped;
}
