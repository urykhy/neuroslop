<script>
  import { Cloud, CloudDrizzle, CloudFog, CloudLightning, CloudSnow, CloudSun, MoonStar, Sun } from 'lucide-svelte';
  let { kind, size = 22, stroke = 1.65 } = $props();
  const icons = { cloud: Cloud, rain: CloudDrizzle, fog: CloudFog, storm: CloudLightning,
    snow: CloudSnow, partly: CloudSun, night: MoonStar, clear: Sun };
  const Icon = $derived(icons[kind] ?? Cloud);
</script>

<Icon {size} strokeWidth={stroke} aria-hidden="true" />
