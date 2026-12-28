.PHONY: vulkan clean

vulkan: _sphere_vk.so

_sphere_vk.so: sphere_vk.c sphere_shader.inc
	$(CC) $(CPPFLAGS) $(CFLAGS) -std=c11 -O2 -Wall -Wextra -fPIC -shared $(LDFLAGS) -o $@ sphere_vk.c -lvulkan

sphere_shader.inc: sphere.comp
	glslc -O -mfmt=c $< -o $@

clean:
	$(RM) _sphere_vk.so sphere_shader.inc
