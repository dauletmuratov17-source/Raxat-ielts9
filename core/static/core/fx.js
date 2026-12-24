// Motion for the site. Front pages (body.fx) get streaks and parallax; every page gets gentle reveals.
(function () {
  const root = document.documentElement;
  const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
  // Pause all animation when the tab is hidden (saves battery)
  document.addEventListener("visibilitychange", () => root.classList.toggle("paused", document.hidden));
  if (calm) return;
  const fx = document.body.classList.contains("fx");

  // Parallax: background layers move slower than the page
  if (fx) {
    let ticking = false;
    const set = () => { root.style.setProperty("--sy", window.scrollY); ticking = false; };
    addEventListener("scroll", () => { if (!ticking) { ticking = true; requestAnimationFrame(set); } }, { passive: true });
    set();
  }

  // Reveal: cards zoom/slide in as they come into view
  const sel = fx
    ? ".stat,.prog.big,.part,.card,.lesson-card,.lrow,.hw-groups a,.fig,.radar,.notsent,.waiting,.bar,table.stack tbody tr,.auth-card,.hero-copy>*"
    : ".card,.lesson-card,.fig,.radar,.bands,.fixfirst,.good-box";
  const items = [...document.querySelectorAll(sel)].filter(el => !el.closest(".writebar,.lesson-nav"));
  const io = new IntersectionObserver(entries => {
    entries.forEach(e => {
      if (!e.isIntersecting) return;
      const el = e.target; el.classList.add("in"); io.unobserve(el);
      el.querySelectorAll(".count").forEach(countUp);
      if (el.classList.contains("count")) countUp(el);
    });
  });  // no margin: a last row near the bottom of the window must still appear
  items.forEach((el, i) => {
    el.classList.add(fx ? "rv" : "rv-soft");
    el.style.setProperty("--d", (i % 6) * 60 + "ms");
    io.observe(el);
  });

  // Numbers count up (front pages): "7/15", "67%", "+5%", "6.5"
  function countUp(el) {
    if (el.dataset.done) return; el.dataset.done = 1;
    const text = el.textContent.trim(), m = text.match(/^([+-]?)(\d+(?:\.\d+)?)(.*)$/);
    if (!m) return;
    const end = parseFloat(m[2]), dec = (m[2].split(".")[1] || "").length, t0 = performance.now(), dur = 1100;
    const step = now => {
      const p = Math.min(1, (now - t0) / dur), e = 1 - Math.pow(1 - p, 3);
      el.textContent = m[1] + (end * e).toFixed(dec) + m[3];
      if (p < 1) requestAnimationFrame(step); else el.textContent = text;
    };
    requestAnimationFrame(step);
  }
  if (fx) document.querySelectorAll(".stat b").forEach(b => { b.classList.add("count"); });
  if (fx) document.querySelectorAll(".stat b.count").forEach(b => { if (!b.closest(".rv")) io.observe(b); });
})();
