// Wi-Fi and lock icons, built as SVG: the status bar and the network list show the same ones.

const NS = "http://www.w3.org/2000/svg";

function node(tag, attrs, parent) {
  const n = document.createElementNS(NS, tag);
  for (const [name, value] of Object.entries(attrs)) n.setAttribute(name, value);
  parent?.append(n);
  return n;
}

const stroke = { fill: "none", stroke: "currentColor", "stroke-width": "2", "stroke-linecap": "round" };
// Innermost first: bars 1 lights the dot, 2..4 one more arc each.
const ARCS = ["M8.5 16a5.5 5.5 0 0 1 7 0", "M5 12.5a10.5 10.5 0 0 1 14 0", "M2 9a15 15 0 0 1 20 0"];

// { kind: "bars" | "alert" | "off", bars: 0..4 }, see wifiIconState.
export function wifiIcon({ kind, bars }, className = "icon") {
  const svg = node("svg", { class: `${className} wifi-${kind}`, viewBox: "0 0 24 24", "aria-hidden": "true" });
  const dim = (level) => (bars >= level ? "1" : "0.25");
  node("circle", { cx: "12", cy: "19.5", r: "1.6", fill: "currentColor", opacity: dim(1) }, svg);
  ARCS.forEach((d, i) => node("path", { d, ...stroke, opacity: dim(i + 2) }, svg));
  if (kind === "off") node("path", { d: "M4 3l16 18", ...stroke }, svg);
  if (kind === "alert") {
    node("path", { d: "M20.5 12.5v5", ...stroke, "stroke-width": "2.6" }, svg);
    node("circle", { cx: "20.5", cy: "21.5", r: "1.5", fill: "currentColor" }, svg);
  }
  return svg;
}

export function lockIcon(label) {
  const svg = node("svg", { class: "icon lock", viewBox: "0 0 24 24", role: "img", "aria-label": label });
  node("rect", { x: "5", y: "11", width: "14", height: "10", rx: "2", fill: "currentColor" }, svg);
  node("path", { d: "M8 11V8a4 4 0 0 1 8 0v3", ...stroke }, svg);
  return svg;
}
