(() => {
  "use strict";

  document.querySelectorAll("#iterations-hang-mug, [data-correction-loop]").forEach(initialize);

  function initialize(panel) {
    const video = panel.querySelector("video");
    const chart = panel.querySelector(".round-improvement-plot");
    if (!video || !chart) return;

    const motion = window.matchMedia("(prefers-reduced-motion: reduce)");
    const stages = JSON.parse(chart.dataset.stages);
    const layout = JSON.parse(chart.dataset.chartLayout);
    const timeline = chart.dataset.curveTimeline ? JSON.parse(chart.dataset.curveTimeline) : stages.flatMap((stage, index) => [
      { time: stage.start, step: index ? stages[index - 1].dataset_step : layout.minStep },
      { time: stage.end - 1 / 30, step: stage.dataset_step }
    ]);
    const reveal = chart.querySelector("[data-chart-reveal]");
    const checkpoints = Array.from(chart.querySelectorAll("[data-chart-checkpoint]"));
    const series = Array.from(chart.querySelectorAll("[data-chart-series]"), node => ({
      id: node.dataset.chartSeries,
      points: JSON.parse(node.dataset.chartPoints),
      label: node.querySelector("[data-chart-label]")
    }));
    const x = step => layout.xStart + (step - layout.minStep) * layout.xPerStep;
    const y = percent => layout.yBottom - percent * layout.yPerPercent;
    let frame = 0;

    function currentStep() {
      if (motion.matches || video.error || video.ended) return layout.maxStep;
      const time = video.currentTime || 0;
      const nextIndex = timeline.findIndex(point => point.time > time);
      if (nextIndex === 0) return timeline[0].step;
      if (nextIndex < 0) return timeline[timeline.length - 1].step;
      const previous = timeline[nextIndex - 1];
      const next = timeline[nextIndex];
      const progress = (time - previous.time) / (next.time - previous.time);
      return previous.step + (next.step - previous.step) * progress;
    }

    function renderStep(step) {
      step = Math.min(layout.maxStep, Math.max(layout.minStep, step));
      reveal.setAttribute("width", String(step >= layout.maxStep ? layout.clipWidth : x(step) - layout.clipLeft));
      checkpoints.forEach(node => node.setAttribute("visibility", Number(node.dataset.chartCheckpoint) <= step + .001 ? "visible" : "hidden"));
      chart.dataset.step = step.toFixed(3);
      // Retain the existing recording API while displaying dataset steps throughout.
      chart.dataset.round = (1 + (step - 10000) / 1000).toFixed(3);
      series.forEach(({ id, points, label }) => {
        const shownStep = Math.max(points[0][0], Math.min(step, points[points.length - 1][0]));
        // Use the last value if a rendered series has multiple points at the same step.
        const nextIndex = points.findIndex(point => point[0] > shownStep);
        const previous = points[nextIndex < 0 ? points.length - 1 : Math.max(0, nextIndex - 1)];
        const next = nextIndex < 0 ? previous : points[nextIndex];
        const fraction = next[0] === previous[0] ? 1 : (shownStep - previous[0]) / (next[0] - previous[0]);
        const percent = previous[1] + (next[1] - previous[1]) * fraction;
        label.setAttribute("visibility", step < points[0][0] ? "hidden" : "visible");
        const width = label.getBBox ? label.getBBox().width : 0;
        const right = x(shownStep) + 8 + width > layout.clipLeft + layout.clipWidth - 5;
        const baseline = Math.min(layout.yBottom - 12, y(percent) + layout[id + "LabelOffset"]);
        label.setAttribute("x", String(x(shownStep) + (right ? -6 : 8)));
        label.setAttribute("y", String(baseline));
        label.setAttribute("text-anchor", right ? "end" : "start");
        if (id === "dense" && right && label.getBBox) {
          const box = label.getBBox();
          const curveY = points.filter(point => point[0] <= step &&
            x(point[0]) >= box.x - 4 && x(point[0]) <= box.x + box.width + 4).map(point => y(point[1]));
          if (curveY.length) {
            const ascent = baseline - box.y, descent = box.height - ascent;
            const below = Math.max(...curveY) + ascent + 8;
            const above = Math.min(...curveY) - descent - 8;
            label.setAttribute("y", String(below + descent < layout.yBottom - 12 ? below : above));
          }
        }
      });
      // Keep the series labels separated while leaving UniKey beside its endpoint.
      const dense = series.find(item => item.id === "dense");
      const unikey = series.find(item => item.id === "unikey");
      if (dense && unikey && dense.label.getBBox && unikey.label.getBBox &&
          step >= dense.points[0][0] && step >= unikey.points[0][0]) {
        const a = dense.label.getBBox(), b = unikey.label.getBBox();
        if (a.x < b.x + b.width + 4 && b.x < a.x + a.width + 4 &&
            a.y < b.y + b.height + 4 && b.y < a.y + a.height + 4) {
          const baseline = Number(dense.label.getAttribute("y"));
          const shifted = b.y + b.height + 6 + baseline - a.y;
          if (shifted + a.y + a.height - baseline < layout.yBottom - 12) {
            dense.label.setAttribute("y", String(shifted));
          } else {
            const ascent = Number(unikey.label.getAttribute("y")) - b.y;
            unikey.label.setAttribute("y", String(a.y - 6 - b.height + ascent));
          }
        }
      }
    }

    function render() { renderStep(currentStep()); }

    // Deterministic standalone chart export uses the same drawing handler.
    chart.addEventListener("unikey:chart-seek", event => {
      if (typeof event.detail === "number" && Number.isFinite(event.detail)) renderStep(event.detail);
    });

    function stop() {
      if (frame) window.cancelAnimationFrame(frame);
      frame = 0;
      render();
    }

    function tick() {
      render();
      frame = !video.paused && !video.ended && !document.hidden && !panel.hidden && !motion.matches
        ? window.requestAnimationFrame(tick) : 0;
    }

    function start() {
      stop();
      tick();
    }

    ["play", "playing"].forEach(event => video.addEventListener(event, start));
    ["pause", "ended", "error"].forEach(event => video.addEventListener(event, stop));
    ["loadedmetadata", "durationchange", "timeupdate", "seeking", "seeked", "emptied", "unikey:task-selected"]
      .forEach(event => video.addEventListener(event, render));
    document.addEventListener("visibilitychange", () => document.hidden ? stop() : start());
    motion.addEventListener("change", start);
    start();
    if (document.fonts) document.fonts.ready.then(render);
  }
})();
