/* Lightweight SVG chart renderer (no external dependencies). */
(function () {
  "use strict";
  const QT = window.QT = window.QT || {};

  function palette(light) {
    return light ? {
      grid: "#dbe4ee", text: "#5b6b7c", up: "#0f9d63", down: "#d64545",
      gold: "#b07a12", blue: "#2f6fbf", violet: "#7c5cd6", area: "rgba(47,111,191,.10)",
      atr: "#d97706", adx: "#7c3aed", tooltip: "rgba(255,255,255,.96)", tooltipText: "#263442"
    } : {
      grid: "#1b2a3a", text: "#8195a9", up: "#41d392", down: "#ff6b6b",
      gold: "#e6b450", blue: "#5aa9ff", violet: "#a78bfa", area: "rgba(90,169,255,.10)",
      atr: "#f2a33c", adx: "#b794ff", tooltip: "rgba(10,17,25,.96)", tooltipText: "#d7e3ef"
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
    const showATR = opts.showATR === true;
    const showADX = opts.showADX === true;
    const showVolume = opts.showVolume !== false;
    const allRows = data.candles;
    const indAll = data.indicators || {};

    const zoom = Math.max(1, Math.min(5, Number(opts.zoom) || 1));
    const total = allRows.length;
    const visible = Math.max(20, Math.min(total, Math.round(total / zoom)));
    const maxOffset = Math.max(0, total - visible);
    const offset = Math.max(0, Math.min(maxOffset, Math.round(Number(opts.offset) || 0)));
    const end = total - offset;
    const start = Math.max(0, end - visible);
    const rows = allRows.slice(start, end);
    const viewInd = (key) => (indAll[key] || []).slice(start, end);

    const W = 900, H = 440;
    const left = 12, right = 118, top = 18, bottom = 44;
    const volH = showVolume ? 44 : 0;
    const paneH = 54, paneGap = 8;
    const paneCount = (showATR ? 1 : 0) + (showADX ? 1 : 0);
    const indicatorH = paneCount ? paneCount * paneH + paneCount * paneGap : 0;
    const priceH = H - top - bottom - (showVolume ? volH + 10 : 0) - indicatorH;
    const plotW = W - left - right;
    const paneTop = top + priceH + (indicatorH ? paneGap : 0);
    const volTop = paneTop + paneCount * paneH + (paneCount ? paneGap : 0);

    let lo = Infinity, hi = -Infinity;
    rows.forEach(r => { lo = Math.min(lo, r.l); hi = Math.max(hi, r.h); });
    viewInd("bb_upper").forEach(v => { if (v != null) hi = Math.max(hi, v); });
    viewInd("bb_lower").forEach(v => { if (v != null) lo = Math.min(lo, v); });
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

    const bbUp = viewInd("bb_upper"), bbLo = viewInd("bb_lower");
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

    const maxV = showVolume ? Math.max.apply(null, rows.map(r => r.v)) : 1;
    rows.forEach((r, i) => {
      const cx = left + step * (i + 0.5);
      const up = r.c >= r.o;
      const color = up ? p.up : p.down;
      const bodyTop = y(Math.max(r.o, r.c));
      const bodyH = Math.max(1.2, Math.abs(y(r.o) - y(r.c)));
      parts.push('<line x1="' + cx.toFixed(1) + '" y1="' + y(r.h).toFixed(1) + '" x2="' + cx.toFixed(1) + '" y2="' + y(r.l).toFixed(1) + '" stroke="' + color + '" stroke-width="1"/>');
      parts.push('<rect x="' + (cx - bw / 2).toFixed(1) + '" y="' + bodyTop.toFixed(1) + '" width="' + bw.toFixed(1) + '" height="' + bodyH.toFixed(1) + '" rx="1" fill="' + color + '"><title>' + esc(r.t) + "  O " + r.o + "  H " + r.h + "  L " + r.l + "  C " + r.c + "</title></rect>");
      if (showVolume) {
        const vh = Math.max(2, r.v / maxV * volH);
        parts.push('<rect x="' + (cx - bw / 2).toFixed(1) + '" y="' + (volTop + volH - vh).toFixed(1) + '" width="' + bw.toFixed(1) + '" height="' + vh.toFixed(1) + '" rx="1" fill="' + color + '" opacity="0.45"/>');
      }
    });

    function line(values, color, width, dash) {
      if (!values || !values.length) return;
      const pts = [];
      values.forEach((v, i) => { if (v != null) pts.push(left + step * (i + 0.5), y(v)); });
      if (pts.length < 4) return;
      let d = "M" + pts[0].toFixed(1) + "," + pts[1].toFixed(1);
      for (let i = 2; i < pts.length; i += 2) d += " L" + pts[i].toFixed(1) + "," + pts[i + 1].toFixed(1);
      parts.push('<path d="' + d + '" fill="none" stroke="' + color + '" stroke-width="' + width + '"' + (dash ? ' stroke-dasharray="' + dash + '"' : "") + ' opacity="0.9"/>');
    }
    if (showEma20) line(viewInd("ema20"), p.gold, 1.5);
    if (showEma50) line(viewInd("ema50"), p.blue, 1.5);

    // indicator panes (ATR price-distance / ADX 0-100)
    let nextPane = paneTop;
    if (showATR) {
      const atr = viewInd("atr14");
      const vals = atr.filter(v => v != null);
      const maxAtr = vals.length ? Math.max.apply(null, vals) * 1.15 : 1;
      parts.push('<line x1="' + left + '" y1="' + nextPane + '" x2="' + (left + plotW) + '" y2="' + nextPane + '" stroke="' + p.grid + '" opacity="0.5"/>');
      parts.push('<text x="' + (left + plotW + 8) + '" y="' + (nextPane + 10) + '" font-size="9" fill="' + p.atr + '">ATR14 ' + fmtPrice(maxAtr, data.meta && data.meta.digits) + "</text>");
      const pts = [];
      atr.forEach((v, i) => { if (v != null) pts.push(left + step * (i + 0.5), nextPane + paneH - (v / maxAtr) * paneH); });
      if (pts.length >= 4) {
        let d = "M" + pts[0].toFixed(1) + "," + pts[1].toFixed(1);
        for (let i = 2; i < pts.length; i += 2) d += " L" + pts[i].toFixed(1) + "," + pts[i + 1].toFixed(1);
        parts.push('<path d="' + d + '" fill="none" stroke="' + p.atr + '" stroke-width="1.3" opacity="0.95"/>');
      }
      nextPane += paneH + paneGap;
    }
    if (showADX) {
      const adx = viewInd("adx14");
      [20, 50, 80].forEach(level => {
        const yy = nextPane + paneH - level / 100 * paneH;
        parts.push('<line x1="' + left + '" y1="' + yy.toFixed(1) + '" x2="' + (left + plotW) + '" y2="' + yy.toFixed(1) + '" stroke="' + p.grid + '" opacity="0.35" stroke-dasharray="2 4"/>');
        parts.push('<text x="' + (left + plotW + 8) + '" y="' + (yy + 3).toFixed(1) + '" font-size="8.5" fill="' + p.text + '">' + level + "</text>");
      });
      const pts = [];
      adx.forEach((v, i) => { if (v != null) pts.push(left + step * (i + 0.5), nextPane + paneH - (v / 100) * paneH); });
      if (pts.length >= 4) {
        let d = "M" + pts[0].toFixed(1) + "," + pts[1].toFixed(1);
        for (let i = 2; i < pts.length; i += 2) d += " L" + pts[i].toFixed(1) + "," + pts[i + 1].toFixed(1);
        parts.push('<path d="' + d + '" fill="none" stroke="' + p.adx + '" stroke-width="1.3" opacity="0.95"/>');
      }
      parts.push('<text x="' + left + '" y="' + (nextPane + 10) + '" font-size="9" fill="' + p.adx + '">ADX14</text>');
    }

    const last = rows[rows.length - 1];
    const ly = y(last.c);
    parts.push('<line x1="' + left + '" y1="' + ly.toFixed(1) + '" x2="' + (left + plotW) + '" y2="' + ly.toFixed(1) + '" stroke="' + p.gold + '" stroke-width="1" stroke-dasharray="4 3" opacity="0.8"/>');
    parts.push('<rect x="' + (left + plotW + 46) + '" y="' + (ly - 8).toFixed(1) + '" width="52" height="16" rx="3" fill="' + p.gold + '" opacity="0.16" stroke="' + p.gold + '" stroke-width="0.8"/>');
    parts.push('<text x="' + (left + plotW + 72) + '" y="' + (ly + 4).toFixed(1) + '" font-size="9.5" fill="' + p.gold + '" text-anchor="middle" font-weight="700">' + fmtPrice(last.c, data.meta && data.meta.digits) + "</text>");

    const labels = 5;
    for (let i = 0; i < labels; i++) {
      const idx = Math.round(i * (rows.length - 1) / (labels - 1));
      const anchor = i === 0 ? "start" : (i === labels - 1 ? "end" : "middle");
      const lx2 = i === 0 ? left : (i === labels - 1 ? left + plotW : left + step * (idx + 0.5));
      parts.push('<text x="' + lx2.toFixed(1) + '" y="' + (H - 8) + '" font-size="9" fill="' + p.text + '" text-anchor="' + anchor + '">' + esc(rows[idx].t) + "</text>");
    }
    parts.push('<text x="' + (left + 4) + '" y="' + (top + 12) + '" font-size="9" fill="' + p.text + '" opacity="0.8">滚轮缩放 · 拖拽平移 · 悬停十字光标</text>');
    parts.push('<g id="chartCross" style="display:none"></g>');

    svg.setAttribute("viewBox", "0 0 " + W + " " + H);
    svg.setAttribute("preserveAspectRatio", "none");
    svg.innerHTML = parts.join("");
    bindInteractions(svg, {
      W, H, top, left, plotW, priceH, step, rows, ind: indAll, start, visible, total,
      offset, zoom, paneTop, paneH, paneCount, volTop, volH, p,
      digits: data.meta && data.meta.digits, opts, showATR, showADX, showVolume
    });
  }

  function bindInteractions(svg, ctx) {
    const { W, H, top, left, plotW, priceH, step, rows, start, visible, total, offset, zoom, p, opts, digits } = ctx;
    svg.style.cursor = "crosshair";
    svg.style.touchAction = "none";
    let drag = null;
    const coords = (ev) => {
      const rect = svg.getBoundingClientRect();
      return {
        x: (ev.clientX - rect.left) * W / Math.max(1, rect.width),
        y: (ev.clientY - rect.top) * H / Math.max(1, rect.height),
        rectW: rect.width
      };
    };
    const hide = () => {
      const g = svg.querySelector("#chartCross");
      if (g) g.setAttribute("style", "display:none");
    };
    const move = (ev) => {
      if (drag) return;
      const { x, y } = coords(ev);
      if (x < left || x > left + plotW) { hide(); return; }
      const idx = Math.max(0, Math.min(rows.length - 1, Math.floor((x - left) / step)));
      const row = rows[idx];
      if (!row) { hide(); return; }
      const cx = left + step * (idx + 0.5);
      const digitsValue = digits == null ? 2 : digits;
      const atrValue = ctx.showATR ? latest(ctx, "atr14", idx) : null;
      const adxValue = ctx.showADX ? latest(ctx, "adx14", idx) : null;
      const lines = [
        row.t,
        "O " + fmtPrice(row.o, digitsValue) + "  H " + fmtPrice(row.h, digitsValue),
        "L " + fmtPrice(row.l, digitsValue) + "  C " + fmtPrice(row.c, digitsValue),
        "V " + row.v
      ];
      if (atrValue != null) lines.push("ATR14 " + atrValue);
      if (adxValue != null) lines.push("ADX14 " + adxValue);
      const boxW = 172, lineH = 13, boxH = 10 + lines.length * lineH;
      const bx = cx > left + plotW / 2 ? Math.max(left + 4, cx - boxW - 12) : Math.min(left + plotW - boxW, cx + 12);
      const by = Math.max(top + 4, Math.min(top + priceH - boxH - 4, y - 10));
      const text = lines.map((line, i) => '<tspan x="' + (bx + 8) + '" dy="' + (i === 0 ? 14 : lineH) + '">' + esc(line) + "</tspan>").join("");
      const g = svg.querySelector("#chartCross");
      if (!g) return;
      g.setAttribute("style", "display:block");
      g.innerHTML =
        '<line x1="' + cx.toFixed(1) + '" y1="' + top + '" x2="' + cx.toFixed(1) + '" y2="' + (ctx.volTop + ctx.volH) + '" stroke="' + p.text + '" stroke-width="0.8" stroke-dasharray="3 3" opacity="0.7"/>' +
        '<line x1="' + left + '" y1="' + y.toFixed(1) + '" x2="' + (left + plotW) + '" y2="' + y.toFixed(1) + '" stroke="' + p.text + '" stroke-width="0.8" stroke-dasharray="3 3" opacity="0.45"/>' +
        '<g><rect x="' + bx + '" y="' + by + '" width="' + boxW + '" height="' + boxH + '" rx="5" fill="' + p.tooltip + '" stroke="' + p.grid + '" stroke-width="0.8"/>' +
        '<text font-size="10" font-family="ui-monospace,Menlo,Consolas,monospace" fill="' + p.tooltipText + '">' + text + "</text></g>";
    };
    svg.onmousemove = move;
    svg.onmouseleave = () => { drag = null; hide(); };
    svg.onmousedown = (ev) => {
      drag = { x: ev.clientX, offset };
      svg.style.cursor = "grabbing";
      if (ev.preventDefault) ev.preventDefault();
    };
    svg.onmouseup = (ev) => {
      if (drag) {
        const dx = (ev.clientX - drag.x) * W / Math.max(1, svg.getBoundingClientRect().width);
        const bars = Math.round(dx / Math.max(1, step));
        if (opts.onPan) opts.onPan(Math.max(0, Math.min(total - visible, drag.offset + bars)));
      }
      drag = null;
      svg.style.cursor = "crosshair";
    };
    svg.onwheel = (ev) => {
      ev.preventDefault();
      const factor = ev.deltaY > 0 ? 0.8 : 1.25;
      const nextZoom = Math.max(1, Math.min(5, zoom * factor));
      if (opts.onZoom) opts.onZoom(nextZoom, offset);
    };
    svg.oncontextmenu = (ev) => ev.preventDefault();
  }

  function latest(ctx, key, index) {
    const values = (ctx.ind && ctx.ind[key]) || [];
    const value = values[ctx.start + index];
    return value == null ? null : value;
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
