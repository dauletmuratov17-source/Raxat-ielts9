// Small band-over-time line chart, drawn as SVG (no libraries needed).
// Usage: <div class="fig" data-chart="points-id" data-series="overall,ta,cc,lr,gra"></div>
(function () {
  const SERIES = {
    overall: { name: "Overall", color: "var(--red)", w: 3 },
    ta: { name: "TA / TR", color: "var(--blue)", w: 1.6 },
    cc: { name: "Coherence", color: "var(--teal)", w: 1.6 },
    lr: { name: "Vocabulary", color: "var(--ochre)", w: 1.6 },
    gra: { name: "Grammar", color: "var(--plum)", w: 1.6 },
  };
  const NS = "http://www.w3.org/2000/svg";
  const el = (tag, attrs, text) => {
    const n = document.createElementNS(NS, tag);
    for (const k in attrs) n.setAttribute(k, attrs[k]);
    if (text != null) n.textContent = text;
    return n;
  };

  function draw(box) {
    const pts = JSON.parse(document.getElementById(box.dataset.chart).textContent);
    const keys = (box.dataset.series || "overall").split(",");
    const pct = !!box.dataset.percent;
    const names = box.dataset.names ? JSON.parse(box.dataset.names) : {};
    const nm = k => k === "overall" ? "Overall" : (names[k] || SERIES[k].name);
    box.innerHTML = "";
    if (!pts.length) {
      box.style.minHeight = "0";
      box.innerHTML = '<div class="empty">The chart appears after the first marked piece.</div>';
      return;
    }
    const W = box.clientWidth || 600, H = 300, L = 36, R = 30, T = 14, B = 42;
    const vals = pts.flatMap(p => keys.map(k => p[k]).filter(v => v != null));
    const top = pct ? 100 : 9, step = pct ? 10 : 1, pad = pct ? 5 : 0.5;
    const lo = Math.max(0, Math.floor((Math.min(...vals) - pad) / step) * step), hi = Math.min(top, Math.ceil((Math.max(...vals) + pad) / step) * step);
    const x = i => L + (pts.length === 1 ? (W - L - R) / 2 : (i * (W - L - R)) / (pts.length - 1));
    const y = v => T + ((hi - v) * (H - T - B)) / (hi - lo || 1);
    const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Band scores over time" });
    for (let b = lo; b <= hi; b += step) {
      svg.append(el("line", { x1: L, x2: W - R, y1: y(b), y2: y(b), stroke: "var(--line)" }));
      svg.append(el("text", { x: L - 8, y: y(b) + 4, "text-anchor": "end", "font-size": 12, fill: "var(--mute)" }, pct ? b + "%" : b));
    }
    pts.forEach((p, i) => {
      svg.append(el("text", { x: x(i), y: H - 22, "text-anchor": "middle", "font-size": 12, fill: "var(--mute)" }, p.label));
      if (p.date) svg.append(el("text", { x: x(i), y: H - 6, "text-anchor": "middle", "font-size": 11, fill: "var(--mute)" }, p.date));
    });
    keys.slice().reverse().forEach(k => {
      const s = SERIES[k];
      const d = pts.map((p, i) => `${i ? "L" : "M"}${x(i)},${y(p[k])}`).join("");
      svg.append(el("path", { d, fill: "none", stroke: s.color, "stroke-width": s.w, "stroke-linejoin": "round" }));
      pts.forEach((p, i) => {
        const c = el("circle", { cx: x(i), cy: y(p[k]), r: k === "overall" ? 4.5 : 3, fill: s.color });
        c.append(el("title", {}, `${nm(k)} ${p.label}: ${pct ? Math.round(p[k]) + "%" : Number(p[k]).toFixed(1)}`));
        svg.append(c);
      });
    });
    box.append(svg);
    const leg = box.nextElementSibling;
    if (leg && leg.classList.contains("legend") && !leg.children.length) {
      leg.innerHTML = keys.map(k => `<span><i style="background:${SERIES[k].color}"></i>${nm(k)}</span>`).join("");
    }
  }

  const boxes = document.querySelectorAll("[data-chart]");
  boxes.forEach(draw);
  let t;
  window.addEventListener("resize", () => { clearTimeout(t); t = setTimeout(() => boxes.forEach(draw), 150); });
})();
