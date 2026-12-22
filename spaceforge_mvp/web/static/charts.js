/* Lightweight canvas charts for training progress and reports. */
(function () {
  'use strict';
  const COL = {
    grid: 'rgba(255,255,255,0.07)',
    axis: 'rgba(255,255,255,0.18)',
    text: '#93a3ba',
    faint: '#98a9c2',
    accent: '#54c8ff',
    accent2: '#5b8cff',
    green: '#3fe08f',
    red: '#ff6b6b',
    amber: '#ffb454',
    violet: '#b69cff',
    mono: 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace',
    sans: 'ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif',
  };

  function setup(canvas) {
    if (!canvas) return null;
    const w = canvas.clientWidth, h = canvas.clientHeight;
    if (w < 12 || h < 12) return null;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
    const ctx = canvas.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    return { ctx, w, h };
  }

  function niceRange(min, max, pad) {
    if (min === max) { min -= 1; max += 1; }
    const span = max - min;
    return [min - span * pad, max + span * pad];
  }

  function drawAxes(ctx, box, opts) {
    const { x, y, w, h } = box;
    ctx.strokeStyle = COL.grid;
    ctx.lineWidth = 1;
    ctx.font = '10px ' + COL.sans;
    ctx.fillStyle = COL.faint;
    for (let i = 0; i <= 4; i++) {
      const gy = y + (h * i) / 4;
      ctx.beginPath(); ctx.moveTo(x, gy); ctx.lineTo(x + w, gy); ctx.stroke();
      if (opts && opts.yLabels) {
        ctx.textAlign = 'right'; ctx.textBaseline = 'middle';
        ctx.fillText(opts.yLabels(i, 4), x - 6, gy);
      }
    }
    ctx.strokeStyle = COL.axis;
    ctx.beginPath(); ctx.moveTo(x, y + h); ctx.lineTo(x + w, y + h); ctx.stroke();
  }

  function attemptLabels(ctx, x, y, width, count) {
    ctx.font = '11px ' + COL.sans;
    ctx.textAlign = 'center'; ctx.textBaseline = 'top'; ctx.fillStyle = COL.text;
    const steps = Math.min(count - 1, Math.max(1, Math.floor(width / 74)));
    for (let tick = 0; tick <= steps; tick++) {
      const index = steps ? Math.round(tick * (count - 1) / steps) : 0;
      ctx.fillText('#' + (index + 1), x(index), y + 5);
    }
  }

  function drawMiniChart(canvas, episodes, bestAttempt) {
    const s = setup(canvas);
    if (!s) return;
    const { ctx, w, h } = s;
    ctx.font = '11px ' + COL.sans;
    if (!episodes || !episodes.length) {
      ctx.fillStyle = COL.faint; ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
      ctx.fillText('Learning curve appears here', w / 2, h / 2);
      return;
    }
    const pad = { l: 34, r: 12, t: 20, b: 20 };
    const bw = w - pad.l - pad.r, bh = h - pad.t - pad.b;
    const rewards = episodes.map((e) => e.reward);
    let lo = Math.min(...rewards), hi = Math.max(...rewards);
    if (lo > 0) lo = 0;
    if (hi < 0) hi = 0;
    const [y0, y1] = niceRange(lo, hi, 0.12);
    const n = episodes.length;
    const X = (i) => pad.l + (n <= 1 ? bw / 2 : (bw * i) / (n - 1));
    const Y = (v) => pad.t + bh * (1 - (v - y0) / (y1 - y0));
    const box = { x: pad.l, y: pad.t, w: bw, h: bh };
    drawAxes(ctx, box, {
      yLabels: (i, count) => {
        const v = y1 - ((y1 - y0) * i) / count;
        return Math.abs(v) >= 100 ? v.toFixed(0) : v.toFixed(0);
      },
    });
    // zero line
    if (y0 < 0 && y1 > 0) {
      ctx.strokeStyle = 'rgba(255,255,255,0.18)';
      ctx.setLineDash([3, 4]);
      ctx.beginPath(); ctx.moveTo(pad.l, Y(0)); ctx.lineTo(pad.l + bw, Y(0)); ctx.stroke();
      ctx.setLineDash([]);
    }
    // area + line
    const grad = ctx.createLinearGradient(0, pad.t, 0, pad.t + bh);
    grad.addColorStop(0, 'rgba(84,200,255,0.22)');
    grad.addColorStop(1, 'rgba(84,200,255,0)');
    ctx.beginPath();
    episodes.forEach((e, i) => { i ? ctx.lineTo(X(i), Y(e.reward)) : ctx.moveTo(X(i), Y(e.reward)); });
    ctx.lineTo(X(n - 1), pad.t + bh);
    ctx.lineTo(X(0), pad.t + bh);
    ctx.closePath();
    ctx.fillStyle = grad; ctx.fill();
    ctx.beginPath();
    episodes.forEach((e, i) => { i ? ctx.lineTo(X(i), Y(e.reward)) : ctx.moveTo(X(i), Y(e.reward)); });
    ctx.strokeStyle = COL.accent; ctx.lineWidth = 1.8; ctx.lineJoin = 'round'; ctx.stroke();
    // success / failure dots
    episodes.forEach((e, i) => {
      ctx.beginPath();
      ctx.arc(X(i), Y(e.reward), e.attempt === bestAttempt ? 3.6 : 2.3, 0, Math.PI * 2);
      ctx.fillStyle = e.success ? COL.green : COL.red;
      ctx.fill();
      if (e.attempt === bestAttempt) {
        ctx.strokeStyle = COL.amber; ctx.lineWidth = 1.4; ctx.stroke();
      }
    });
    ctx.fillStyle = COL.faint; ctx.font = '10px ' + COL.sans;
    ctx.textAlign = 'left'; ctx.textBaseline = 'top';
    ctx.fillText('reward', pad.l, 4);
    ctx.textAlign = 'right';
    ctx.fillText('attempt ' + episodes[episodes.length - 1].attempt, w - pad.r, 4);
    ctx.textAlign = 'center'; ctx.textBaseline = 'top';
    ctx.fillStyle = COL.faint;
    ctx.fillText('1', pad.l, pad.t + bh + 4);
    if (n > 1) ctx.fillText(String(n), pad.l + bw, pad.t + bh + 4);
  }

  function drawRewardChart(canvas, curve) {
    const s = setup(canvas);
    if (!s) return;
    const { ctx, w, h } = s;
    ctx.font = '11px ' + COL.sans;
    if (!curve || !curve.attempts || !curve.attempts.length) {
      ctx.fillStyle = COL.faint; ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
      ctx.fillText('No training data yet', w / 2, h / 2);
      return;
    }
    const pad = { l: 40, r: 14, t: 22, b: 22 };
    const bw = w - pad.l - pad.r, bh = h - pad.t - pad.b;
    const rewards = curve.rewards;
    let lo = Math.min(...rewards, 0), hi = Math.max(...rewards, 10);
    const [y0, y1] = niceRange(lo, hi, 0.12);
    const n = rewards.length;
    const X = (i) => pad.l + (n <= 1 ? bw / 2 : (bw * i) / (n - 1));
    const Y = (v) => pad.t + bh * (1 - (v - y0) / (y1 - y0));
    drawAxes(ctx, { x: pad.l, y: pad.t, w: bw, h: bh }, {
      yLabels: (i, count) => Math.round(y1 - ((y1 - y0) * i) / count),
    });
    if (y0 < 0 && y1 > 0) {
      ctx.strokeStyle = 'rgba(255,255,255,0.2)';
      ctx.setLineDash([4, 4]);
      ctx.beginPath(); ctx.moveTo(pad.l, Y(0)); ctx.lineTo(pad.l + bw, Y(0)); ctx.stroke();
      ctx.setLineDash([]);
    }
    // raw rewards faint line
    ctx.beginPath();
    rewards.forEach((v, i) => { i ? ctx.lineTo(X(i), Y(v)) : ctx.moveTo(X(i), Y(v)); });
    ctx.strokeStyle = 'rgba(84,200,255,0.35)'; ctx.lineWidth = 1.2; ctx.stroke();
    // moving average
    ctx.beginPath();
    curve.moving_reward.forEach((v, i) => { i ? ctx.lineTo(X(i), Y(v)) : ctx.moveTo(X(i), Y(v)); });
    ctx.strokeStyle = COL.accent; ctx.lineWidth = 2.4; ctx.lineJoin = 'round'; ctx.stroke();
    // success dots
    rewards.forEach((v, i) => {
      ctx.beginPath();
      ctx.arc(X(i), Y(v), curve.success[i] ? 3.1 : 2.2, 0, Math.PI * 2);
      ctx.fillStyle = curve.success[i] ? COL.green : COL.red;
      ctx.fill();
    });
    ctx.fillStyle = COL.text; ctx.font = '10.5px ' + COL.sans;
    ctx.textAlign = 'left'; ctx.textBaseline = 'top';
    ctx.fillText('Green for success, red for failure', pad.l, 5, bw);
    attemptLabels(ctx, X, pad.t + bh, bw, n);
  }

  function drawSuccessChart(canvas, curve) {
    const s = setup(canvas);
    if (!s) return;
    const { ctx, w, h } = s;
    ctx.font = '11px ' + COL.sans;
    if (!curve || !curve.attempts || !curve.attempts.length) {
      ctx.fillStyle = COL.faint; ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
      ctx.fillText('No training data yet', w / 2, h / 2);
      return;
    }
    const pad = { l: 40, r: 14, t: 20, b: 20 };
    const bw = w - pad.l - pad.r, bh = h - pad.t - pad.b;
    const n = curve.attempts.length;
    const X = (i) => pad.l + (n <= 1 ? bw / 2 : (bw * i) / (n - 1));
    const Y = (v) => pad.t + bh * (1 - v);
    drawAxes(ctx, { x: pad.l, y: pad.t, w: bw, h: bh }, {
      yLabels: (i, count) => Math.round((1 - i / count) * 100) + '%',
    });
    const rates = curve.moving_success_rate;
    ctx.beginPath();
    rates.forEach((v, i) => { i ? ctx.lineTo(X(i), Y(v)) : ctx.moveTo(X(i), Y(v)); });
    ctx.lineTo(X(n - 1), pad.t + bh);
    ctx.lineTo(X(0), pad.t + bh);
    ctx.closePath();
    const grad = ctx.createLinearGradient(0, pad.t, 0, pad.t + bh);
    grad.addColorStop(0, 'rgba(63,224,143,0.3)');
    grad.addColorStop(1, 'rgba(63,224,143,0.02)');
    ctx.fillStyle = grad; ctx.fill();
    ctx.beginPath();
    rates.forEach((v, i) => { i ? ctx.lineTo(X(i), Y(v)) : ctx.moveTo(X(i), Y(v)); });
    ctx.strokeStyle = COL.green; ctx.lineWidth = 2.4; ctx.lineJoin = 'round'; ctx.stroke();
    ctx.fillStyle = COL.text; ctx.font = '10.5px ' + COL.sans;
    ctx.textAlign = 'left'; ctx.textBaseline = 'top';
    ctx.fillText('Success rate (moving window of ' + curve.window + ')', pad.l, 4);
    attemptLabels(ctx, X, pad.t + bh, bw, n);
  }

  function drawCompareChart(canvas, series) {
    const s = setup(canvas);
    if (!s) return;
    const { ctx, w, h } = s;
    ctx.font = '11px ' + COL.sans;
    const pad = { l: 40, r: 14, t: 20, b: 22 };
    const bw = w - pad.l - pad.r, bh = h - pad.t - pad.b;
    const maxN = Math.max(1, ...series.map((sr) => sr.curve.attempts.length));
    const X = (i) => pad.l + (maxN <= 1 ? bw / 2 : (bw * i) / (maxN - 1));
    const Y = (v) => pad.t + bh * (1 - v);
    drawAxes(ctx, { x: pad.l, y: pad.t, w: bw, h: bh }, {
      yLabels: (i, count) => Math.round((1 - i / count) * 100) + '%',
    });
    series.forEach((sr, index) => {
      const rates = sr.curve.moving_success_rate || [];
      if (!rates.length) return;
      ctx.beginPath();
      rates.forEach((v, i) => { i ? ctx.lineTo(X(i), Y(v)) : ctx.moveTo(X(i), Y(v)); });
      ctx.setLineDash(index ? [] : [6, 4]);
      ctx.strokeStyle = sr.color; ctx.lineWidth = 2.4; ctx.lineJoin = 'round'; ctx.stroke();
      ctx.setLineDash([]);
      ctx.beginPath(); ctx.arc(X(rates.length - 1), Y(rates.at(-1)), 3, 0, Math.PI * 2);
      ctx.fillStyle = sr.color; ctx.fill();
    });
    ctx.fillStyle = COL.text; ctx.font = '10.5px ' + COL.sans;
    ctx.textAlign = 'left'; ctx.textBaseline = 'top';
    ctx.fillText('Rolling success rate by attempt', pad.l, 4);
    attemptLabels(ctx, X, pad.t + bh, bw, maxN);
  }

  window.SFCharts = { drawMiniChart, drawRewardChart, drawSuccessChart, drawCompareChart };
})();
