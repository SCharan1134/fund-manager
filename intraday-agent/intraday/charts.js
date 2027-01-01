(function () {
  "use strict";
  var root = document.documentElement, button = document.getElementById("theme");
  function dark() {
    var t = root.getAttribute("data-theme");
    return t ? t === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
  }
  function label() { button.textContent = dark() ? "Light mode" : "Dark mode"; }
  try { var saved = localStorage.getItem("theme"); if (saved) root.setAttribute("data-theme", saved); } catch (e) {}
  label();
  button.addEventListener("click", function () {
    var next = dark() ? "light" : "dark";
    root.setAttribute("data-theme", next);
    try { localStorage.setItem("theme", next); } catch (e) {}
    label();
  });

  var NS = "http://www.w3.org/2000/svg";
  function add(parent, tag, attrs, text) {
    var n = document.createElementNS(NS, tag);
    for (var k in attrs) n.setAttribute(k, attrs[k]);
    if (text !== undefined) n.textContent = text;
    parent.appendChild(n);
    return n;
  }
  function ticks(lo, hi, want) {
    var raw = (hi - lo) / want, mag = Math.pow(10, Math.floor(Math.log10(raw)));
    var step = [1, 2, 2.5, 5, 10].map(function (m) { return m * mag; }).find(function (s) { return s >= raw; });
    var out = [];
    for (var v = Math.ceil(lo / step) * step; v <= hi + step * 1e-6; v += step) out.push(v);
    return { values: out, digits: step >= 1 && step % 1 === 0 ? 0 : Math.min(2, Math.ceil(-Math.log10(step)) + (step / mag === 2.5 ? 1 : 0)) };
  }
  function fmt(v, digits) {
    return v.toLocaleString("en-IN", { minimumFractionDigits: digits, maximumFractionDigits: digits });
  }

  function draw(box, c) {
    box.textContent = "";
    var W = box.clientWidth, H = box.clientHeight, n = c.labels.length;
    if (!W || !n) return;
    var all = [];
    c.series.forEach(function (s) { all = all.concat(s.values); });
    (c.lines || []).forEach(function (l) { all.push(l.value); });
    (c.marks || []).forEach(function (m) { all.push(m.value); });
    var lo = Math.min.apply(null, all), hi = Math.max.apply(null, all), pad = (hi - lo || hi * 0.01) * 0.08;
    lo -= pad; hi += pad;
    var tk = ticks(lo, hi, H < 200 ? 3 : 5), L = 0;
    tk.values.forEach(function (v) { L = Math.max(L, fmt(v, tk.digits).length * 7 + 10); });
    var T = 10, R = 12, B = 24;
    function x(i) { return n === 1 ? (L + W - R) / 2 : L + (W - L - R) * i / (n - 1); }
    function y(v) { return T + (H - T - B) * (hi - v) / (hi - lo); }
    var svg = add(box, "svg", { viewBox: "0 0 " + W + " " + H, role: "img", "aria-label": c.title });
    tk.values.forEach(function (v) {
      add(svg, "line", { x1: L, x2: W - R, y1: y(v), y2: y(v), stroke: "var(--grid)" });
      add(svg, "text", { x: L - 8, y: y(v) + 4, "text-anchor": "end" }, fmt(v, tk.digits));
    });
    var shown = Math.min(n, Math.max(2, Math.floor((W - L) / 110)));
    for (var k = 0; k < shown; k++) {
      var i = shown === 1 ? 0 : Math.round(k * (n - 1) / (shown - 1));
      add(svg, "text", { x: x(i), y: H - 6, "text-anchor": n === 1 ? "middle" : k === 0 ? "start" : k === shown - 1 ? "end" : "middle" }, c.labels[i]);
    }
    (c.lines || []).forEach(function (l) {
      add(svg, "line", { x1: L, x2: W - R, y1: y(l.value), y2: y(l.value), stroke: "var(--soft)", "stroke-width": 1.5, "stroke-dasharray": "6 4" });
    });
    c.series.forEach(function (s) {
      var d = s.values.map(function (v, j) { return (j ? "L" : "M") + x(j).toFixed(1) + " " + y(v).toFixed(1); }).join("");
      add(svg, "path", { d: d, fill: "none", stroke: "var(--" + s.color + ")", "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round" });
      if (!c.marks) add(svg, "circle", { cx: x(n - 1), cy: y(s.values[n - 1]), r: 4, fill: "var(--" + s.color + ")", stroke: "var(--card)", "stroke-width": 2 });
    });
    (c.marks || []).forEach(function (m) {
      var px = x(m.at), py = y(m.value), style = { fill: "var(--ink)", stroke: "var(--card)", "stroke-width": 2 };
      style.d = m.kind === "entry" ? "M" + px + " " + (py - 7) + "l7 12h-14z" : "M" + (px - 5) + " " + (py - 5) + "h10v10h-10z";
      add(svg, "path", style);
    });

    var cross = add(svg, "line", { y1: T, y2: H - B, stroke: "var(--axis)", visibility: "hidden" });
    var tip = document.createElement("div"); tip.className = "tip"; tip.hidden = true; box.appendChild(tip);
    var at = n - 1;
    function row(value, name, color) {
      var d = document.createElement("div"), s = document.createElement("strong"), key = document.createElement("span");
      if (color) { key.className = "key k" + color.slice(1); d.appendChild(key); }
      s.textContent = value; d.appendChild(s); d.appendChild(document.createTextNode(name)); tip.appendChild(d);
    }
    function show(i) {
      at = Math.max(0, Math.min(n - 1, i));
      cross.setAttribute("x1", x(at)); cross.setAttribute("x2", x(at)); cross.setAttribute("visibility", "visible");
      tip.textContent = ""; tip.hidden = false;
      var head = document.createElement("div"); head.className = "soft"; head.textContent = c.labels[at]; tip.appendChild(head);
      c.series.forEach(function (s) { row("Rs " + fmt(s.values[at], 2), s.name, s.color); });
      (c.marks || []).forEach(function (m) { if (m.at === at) row("Rs " + fmt(m.value, 2), m.kind === "entry" ? "Entry" : "Exit"); });
      (c.lines || []).forEach(function (l) { row("Rs " + fmt(l.value, 2), l.name); });
      tip.style.left = Math.max(0, Math.min(W - tip.offsetWidth, x(at) < W / 2 ? x(at) + 12 : x(at) - tip.offsetWidth - 12)) + "px";
    }
    function hide() { cross.setAttribute("visibility", "hidden"); tip.hidden = true; }
    function move(e) {
      var px = e.clientX - box.getBoundingClientRect().left;
      show(n === 1 ? 0 : Math.round((px - L) / (W - L - R) * (n - 1)));
    }
    box.onpointermove = move; box.onpointerdown = move; box.onpointerleave = hide;
    box.onfocus = function () { if (tip.hidden) show(at); }; box.onblur = hide;
    box.onkeydown = function (e) {
      if (e.key === "ArrowLeft") show(at - 1);
      else if (e.key === "ArrowRight") show(at + 1);
      else if (e.key === "Escape") hide();
      else return;
      e.preventDefault();
    };
  }

  var data = JSON.parse(document.getElementById("data").textContent);
  document.querySelectorAll("[data-chart]").forEach(function (box) {
    var c = data[box.getAttribute("data-chart")], width = 0;
    box.tabIndex = 0;
    new ResizeObserver(function () {
      if (box.clientWidth !== width) { width = box.clientWidth; draw(box, c); }
    }).observe(box);
  });
})();
