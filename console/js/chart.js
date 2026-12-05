/* Lightweight SVG chart renderer (no external dependencies). */
(function () {
  "use strict";
  const QT = window.QT = window.QT || {};

  function palette(light) {
    return light ? {
      grid: "#dbe4ee", text: "#5b6b7c", up: "#0f9d63", down: "#d64545",
      gold: "#b07a12", blue: "#2f6fbf", violet: "#7c5cd6", area: "rgba(47,111,191,.10)"
    } : {
      grid: "#1b2a3a", text: "#8195a9", up: "#41d392", down: "#ff6b6b",
      gold: "#e6b450", blue: "#5aa9ff", violet: "#a78bfa", area: "rgba(90,169,255,.10)"
    };
  }

  function esc(s) { return String(s).replace(/[&<>]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c])); }

  function candles(svg, data, opts) {
    if (!svg || !data || !data.candles || !data.candles.length) return;
    opts = opts || {};
    const p = palette(!!opts.light);
    const showBB = opts.showBB !== false;
    const showEma20 = opts.showEma20 !== false;
    const showEma50 = opts.showEma50 !== false;
    const rows = data.candles;
    const ind = data.indicators || {};
    const W = 900, H = 380;
    const left = 12, right = 118, top = 18, bottom = 44, volH = 52;
    const plotW = W - left - right;
    const priceH = H - top - bottom - volH - 12;
    const volTop = top + priceH + 10;

    let lo = Infinity, hi = -Infinity;
    rows.forEach(r => { lo = Math.min(lo, r.l); hi = Math.max(hi, r.h); });
    (ind.bb_upper || []).forEach(v => { if (v != null) hi = Math.max(hi, v); });
    (ind.bb_lower || []).forEach(v => { if (v != null) lo = Math.min(lo, v); });
    const pad = (hi - lo) * 0.06 || 0.001;
    lo -= pad; hi += pad;
    const y = v => top + (hi - v) / (hi - lo) * priceH;
    const step = plotW / rows.length;
    const bw = Math.min(9, Math.max(2.5, step * 0.58));
    const parts = [];

    parts.push('<rect x="0" y="0" width="' + W + '" height="' + H + '" fill="none"/>');
    for (let i = 0; i <= 4; i++) {
      const gy = top + priceH * i / 4;
      const val = hi - (hi - lo) * i / 4;
      parts.push('<line x1="' + left + '" y1="' + gy + '" x2="' + (left + plotW) + '" y2="' + gy + '" stroke="' + p.grid + '" stroke-width="1" opacity="0.65"/>');
      parts.push('<text x="' + (left + plotW + 8) + '" y="' + (gy + 3) + '" font-size="10" fill="' + p.text + '" text-anchor="start">' + fmtPrice(val, data.meta && data.meta.digits) + "</text>");
    }

    // Bollinger band
    const bbUp = ind.bb_upper || [], bbLo = ind.bb_lower || [];
    if (showBB && bbUp.some(v => v != null) && bbLo.some(v => v != null)) {
      const upPts = [], loPts = [];
      rows.forEach((r, i) => {
        if (bbUp[i] != null) upPts.push([left + step * (i + 0.5), y(bbUp[i])]);
        if (bbLo[i] != null) loPts.push([left + step * (i + 0.5), y(bbLo[i])]);
      });
      if (upPts.length && loPts.length) {
        const path = upPts.map((pt, i) => (i ? "L" : "M") + pt[0].toFixed(1) + "," + pt[1].toFixed(1)).join(" ")
          + " L" + loPts.slice().reverse().map(pt => pt[0].toFixed(1) + "," + pt[1].toFixed(1)).join(" L") + " Z";
        parts.push('<path d="' + path + '" fill="' + p.area + '" stroke="none"/>');
        parts.push('<polyline points="' + upPts.map(pt => pt[0].toFixed(1) + "," + pt[1].toFixed(1)).join(" ") + '" fill="none" stroke="' + p.violet + '" stroke-width="1" opacity="0.55" stroke-dasharray="3 4"/>');
        parts.push('<polyline points="' + loPts.map(pt => pt[0].toFixed(1) + "," + pt[1].toFixed(1)).join(" ") + '" fill="none" stroke="' + p.violet + '" stroke-width="1" opacity="0.55" stroke-dasharray="3 4"/>');
      }
    }

    // Candles + volume
    const maxV = Math.max.apply(null, rows.map(r => r.v));
    rows.forEach((r, i) => {
      const cx = left + step * (i + 0.5);
      const up = r.c >= r.o;
      const color = up ? p.up : p.down;
      const bodyTop = y(Math.max(r.o, r.c));
      const bodyH = Math.max(1.2, Math.abs(y(r.o) - y(r.c)));
      parts.push('<line x1="' + cx.toFixed(1) + '" y1="' + y(r.h).toFixed(1) + '" x2="' + cx.toFixed(1) + '" y2="' + y(r.l).toFixed(1) + '" stroke="' + color + '" stroke-width="1"/>');
      parts.push('<rect x="' + (cx - bw / 2).toFixed(1) + '" y="' + bodyTop.toFixed(1) + '" width="' + bw.toFixed(1) + '" height="' + bodyH.toFixed(1) + '" rx="1" fill="' + color + '"><title>' + esc(r.t) + "  O " + r.o + "  H " + r.h + "  L " + r.l + "  C " + r.c + "</title></rect>");
      const vh = Math.max(2, r.v / maxV * volH);
      parts.push('<rect x="' + (cx - bw / 2).toFixed(1) + '" y="' + (volTop + volH - vh).toFixed(1) + '" width="' + bw.toFixed(1) + '" height="' + vh.toFixed(1) + '" rx="1" fill="' + color + '" opacity="0.45"/>');
    });

    // EMAs
    function line(arr, color, width, dash) {
      if (!arr || !arr.length) return;
      const pts = [];
      arr.forEach((v, i) => { if (v != null) pts.push(left + step * (i + 0.5), y(v)); });
      if (pts.length < 4) return;
      let d = "M" + pts[0].toFixed(1) + "," + pts[1].toFixed(1);
      for (let i = 2; i < pts.length; i += 2) d += " L" + pts[i].toFixed(1) + "," + pts[i + 1].toFixed(1);
      parts.push('<path d="' + d + '" fill="none" stroke="' + color + '" stroke-width="' + width + '"' + (dash ? ' stroke-dasharray="' + dash + '"' : "") + ' opacity="0.9"/>');
    }
    if (showEma20) line(ind.ema20, p.gold, 1.5);
    if (showEma50) line(ind.ema50, p.blue, 1.5);

    // Current price
    const last = rows[rows.length - 1];
    const ly = y(last.c);
    parts.push('<line x1="' + left + '" y1="' + ly.toFixed(1) + '" x2="' + (left + plotW) + '" y2="' + ly.toFixed(1) + '" stroke="' + p.gold + '" stroke-width="1" stroke-dasharray="4 3" opacity="0.8"/>');
    parts.push('<rect x="' + (left + plotW + 46) + '" y="' + (ly - 8).toFixed(1) + '" width="52" height="16" rx="3" fill="' + p.gold + '" opacity="0.16" stroke="' + p.gold + '" stroke-width="0.8"/>');
    parts.push('<text x="' + (left + plotW + 72) + '" y="' + (ly + 4).toFixed(1) + '" font-size="9.5" fill="' + p.gold + '" text-anchor="middle" font-weight="700">' + fmtPrice(last.c, data.meta && data.meta.digits) + "</text>");

    // X labels
    const labels = 5;
    for (let i = 0; i < labels; i++) {
      const idx = Math.round(i * (rows.length - 1) / (labels - 1));
      const anchor = i === 0 ? "start" : (i === labels - 1 ? "end" : "middle");
      const lx2 = i === 0 ? left : (i === labels - 1 ? left + plotW : left + step * (idx + 0.5));
      parts.push('<text x="' + lx2.toFixed(1) + '" y="' + (H - 8) + '" font-size="9" fill="' + p.text + '" text-anchor="' + anchor + '">' + esc(rows[idx].t) + "</text>");
    }

    // legend is rendered as HTML in the card header

    svg.setAttribute("viewBox", "0 0 " + W + " " + H);
    svg.setAttribute("preserveAspectRatio", "none");
    svg.innerHTML = parts.join("");
  }

  function fmtPrice(v, digits) {
    const d = digits == null ? 2 : digits;
    return Number(v).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
  }

  function sparkline(svg, points, opts) {
    if (!svg || !points || points.length < 2) return;
    opts = opts || {};
    const p = palette(!!opts.light);
    const W = 600, H = 150, pad = 10;
    const vals = points.map(x => x.v);
    let lo = Math.min.apply(null, vals), hi = Math.max.apply(null, vals);
    const spread = (hi - lo) || 1; lo -= spread * 0.08; hi += spread * 0.08;
    const x = i => pad + i * (W - pad * 2) / (points.length - 1);
    const y = v => pad + (hi - v) / (hi - lo) * (H - pad * 2);
    let d = "M" + x(0).toFixed(1) + "," + y(points[0].v).toFixed(1);
    for (let i = 1; i < points.length; i++) d += " L" + x(i).toFixed(1) + "," + y(points[i].v).toFixed(1);
    const area = d + " L" + x(points.length - 1).toFixed(1) + "," + (H - pad) + " L" + pad + "," + (H - pad) + " Z";
    const color = points[points.length - 1].v >= points[0].v ? p.up : p.down;
    svg.setAttribute("viewBox", "0 0 " + W + " " + H);
    svg.setAttribute("preserveAspectRatio", "none");
    svg.innerHTML =
      '<path d="' + area + '" fill="' + color + '" opacity="0.10"/>' +
      '<path d="' + d + '" fill="none" stroke="' + color + '" stroke-width="2"/>' +
      '<circle cx="' + x(points.length - 1).toFixed(1) + '" cy="' + y(points[points.length - 1].v).toFixed(1) + '" r="3.2" fill="' + color + '"/>' +
      '<text x="' + pad + '" y="' + (H - 2) + '" font-size="9" fill="' + p.text + '">' + esc(points[0].t) + "</text>" +
      '<text x="' + (W - pad) + '" y="' + (H - 2) + '" font-size="9" fill="' + p.text + '" text-anchor="end">' + esc(points[points.length - 1].t) + "</text>";
  }

  QT.chart = { candles, sparkline, fmtPrice };
})();
