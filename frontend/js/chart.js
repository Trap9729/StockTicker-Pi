// Thin uPlot wrapper for the sparkline-style charts on the board: no axes, no cursor, no legend.
// Price limits are drawn as dashed horizontal lines (only when inside the visible price range,
// so a far-away limit does not flatten the curve).
//
// The container may not be laid out yet when mountChart is called (the board builds rows
// detached), so the plot is created from a ResizeObserver callback, which runs before the
// first paint.

import uPlot from "../vendor/uplot/uPlot.esm.js";

const UP = "#22c55e";
const DOWN = "#ef4444";
const LIMIT = "rgba(255, 255, 255, 0.55)";

function toData(series) {
  const xs = [];
  const ys = [];
  for (const p of series.points) {
    xs.push(p.t);
    ys.push(typeof p.price === "number" ? p.price : null); // Yahoo gaps stay gaps
  }
  return [xs, ys];
}

export function mountChart(container, series, { limits = [], up = true } = {}) {
  let plot = null;
  let cur = { series, limits, up };
  let dead = false;

  function drawLimits(u) {
    const { ctx, bbox } = u;
    const [lo, hi] = [u.scales.y.min, u.scales.y.max];
    ctx.save();
    ctx.strokeStyle = LIMIT;
    ctx.lineWidth = Math.max(1, Math.round(devicePixelRatio));
    ctx.setLineDash([6 * devicePixelRatio, 5 * devicePixelRatio]);
    for (const lim of cur.limits) {
      if (typeof lim.level !== "number" || lim.level < lo || lim.level > hi) continue;
      const y = Math.round(u.valToPos(lim.level, "y", true));
      ctx.beginPath();
      ctx.moveTo(bbox.left, y);
      ctx.lineTo(bbox.left + bbox.width, y);
      ctx.stroke();
    }
    ctx.restore();
  }

  function colour() {
    return cur.up ? UP : DOWN;
  }

  function create(width, height) {
    plot = new uPlot(
      {
        width,
        height,
        padding: [4, 2, 4, 2],
        cursor: { show: false },
        legend: { show: false },
        select: { show: false },
        axes: [{ show: false }, { show: false }],
        scales: {
          x: { time: true },
          y: {
            range: (u, min, max) => {
              const pad = (max - min) * 0.08 || Math.abs(max) * 0.01 || 1;
              return [min - pad, max + pad];
            },
          },
        },
        series: [
          {},
          { stroke: colour(), width: 2, fill: `${colour()}22`, spanGaps: true, points: { show: false } },
        ],
        hooks: { draw: [drawLimits] },
      },
      toData(cur.series),
      container,
    );
  }

  const ro = new ResizeObserver((entries) => {
    if (dead) return;
    const { width, height } = entries[0].contentRect;
    if (width < 2 || height < 2) return;
    if (!plot) create(Math.floor(width), Math.floor(height));
    else plot.setSize({ width: Math.floor(width), height: Math.floor(height) });
  });
  ro.observe(container);

  return {
    update(nextSeries, nextLimits = cur.limits, nextUp = cur.up) {
      cur = { series: nextSeries, limits: nextLimits, up: nextUp };
      if (!plot) return;
      const c = colour();
      plot.series[1].stroke = () => c;
      plot.series[1].fill = () => `${c}22`;
      plot.setData(toData(nextSeries));
    },
    destroy() {
      dead = true;
      ro.disconnect();
      if (plot) plot.destroy();
      plot = null;
    },
  };
}
