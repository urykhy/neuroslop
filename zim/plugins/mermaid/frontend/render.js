import mermaid from "mermaid";

// Text in SVG (rather than HTML foreignObject) survives conversion to PNG.
mermaid.initialize({
  startOnLoad: false,
  securityLevel: "strict",
  htmlLabels: false,
  suppressErrorRendering: true,
  secure: ["secure", "securityLevel", "startOnLoad", "maxTextSize", "maxEdges",
    "suppressErrorRendering", "dompurifyConfig", "htmlLabels"],
});

const send = (payload) => window.webkit.messageHandlers.mermaid.postMessage(JSON.stringify(payload));
const staging = document.getElementById("staging");

async function toPng(svgText) {
  const svg = new DOMParser().parseFromString(svgText, "image/svg+xml").documentElement;
  if (svg.localName !== "svg") throw new Error("Mermaid did not return an SVG diagram.");
  if (svg.querySelector("foreignObject")) {
    throw new Error("This diagram uses HTML labels. Use plain text labels for PNG export.");
  }
  const { width, height } = svg.viewBox.baseVal;
  if (!(width > 0 && height > 0)) throw new Error("The diagram has no visible content.");

  // Keep small diagrams sharp without creating unbounded canvases for large diagrams.
  const scale = Math.min(1, 2000 / Math.max(width, height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.ceil(width * scale));
  canvas.height = Math.max(1, Math.ceil(height * scale));
  svg.style.removeProperty("max-width");
  svg.setAttribute("width", canvas.width);
  svg.setAttribute("height", canvas.height);

  const blob = new Blob([new XMLSerializer().serializeToString(svg)], { type: "image/svg+xml" });
  const url = URL.createObjectURL(blob);
  try {
    const image = new Image();
    image.src = url;
    await image.decode();
    const context = canvas.getContext("2d");
    context.fillStyle = "#ffffff";
    context.fillRect(0, 0, canvas.width, canvas.height);
    context.drawImage(image, 0, 0, canvas.width, canvas.height);
    return canvas.toDataURL("image/png");
  } finally {
    URL.revokeObjectURL(url);
  }
}

window.renderDiagram = async (id, source) => {
  try {
    await document.fonts.ready;
    const { svg } = await mermaid.render(`diagram-${id}`, source, staging);
    send({ kind: "rendered", id, png: await toPng(svg) });
  } catch (error) {
    send({ kind: "failed", id, error: error?.message || String(error) });
  } finally {
    staging.replaceChildren();
  }
};

send({ kind: "ready" });
