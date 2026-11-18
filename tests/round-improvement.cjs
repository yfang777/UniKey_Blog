/* Verify continuous videos, recorded shoe placement timing, and chart holds. */
const assert = require('assert');
const fs = require('fs');
const vm = require('vm');
const root = __dirname + '/..';
const data = JSON.parse(fs.readFileSync(root + '/data/correction-loop.json', 'utf8'));
const html = fs.readFileSync(root + '/index.html', 'utf8');
const source = fs.readFileSync(root + '/assets/round-improvement.js', 'utf8');
const percent = point => point.illustrative ? 100 * point.success_rate : 100 * point.successes / point.trials;

function element() {
  return {
    attrs: {}, handlers: {}, dataset: {},
    setAttribute(name, value) { this.attrs[name] = value; },
    addEventListener(name, handler) { (this.handlers[name] || (this.handlers[name] = [])).push(handler); },
    fire(name, detail) { (this.handlers[name] || []).forEach(handler => handler({ detail })); }
  };
}

function fixture(task, reducedMotion = false) {
  const markup = html.match(new RegExp('<figure class="automatic-corrections-video" id="iterations-' + task.id + '"[\\s\\S]*?</figure>'))[0];
  const layout = JSON.parse(markup.match(/data-chart-layout="([^"]+)"/)[1].replace(/&quot;/g, '"'));
  const video = Object.assign(element(), {
    currentTime: 0, paused: true, ended: false, error: null, loadCalls: 0,
    src: markup.match(/<source src="([^"]+)"/)[1],
    pause() { this.paused = true; this.fire('pause'); },
    play() { this.paused = false; this.fire('play'); return Promise.resolve(); },
    load() { this.loadCalls++; this.currentTime = 0; this.ended = false; this.error = null; this.fire('emptied'); }
  });
  const reveal = element();
  const checkpoints = task.series.flatMap(series => series.points.map(point =>
    Object.assign(element(), { dataset: { chartCheckpoint: String(point.steps) } })));
  const nodes = task.series.map(series => {
    const label = element();
    const rendered = markup.match(new RegExp('data-chart-series="' + series.id + '" data-chart-points="([^"]+)"'))[1].replace(/&quot;/g, '"');
    return { label, dataset: { chartSeries: series.id, chartPoints: rendered }, querySelector() { return label; } };
  });
  const chart = Object.assign(element(), {
    dataset: { stages: JSON.stringify(task.timeline), curveTimeline: JSON.stringify(task.curve_timeline), chartLayout: JSON.stringify(layout) },
    querySelector() { return reveal; },
    querySelectorAll(selector) { return selector === '[data-chart-checkpoint]' ? checkpoints : nodes; }
  });
  const panel = { hidden: false, dataset: {}, querySelector(selector) { return selector === 'video' ? video : chart; } };
  const doc = Object.assign(element(), { hidden: false, querySelectorAll() { return [panel]; } });
  const motion = Object.assign(element(), { matches: reducedMotion });
  const scheduled = new Map(); let id = 0;
  const win = {
    matchMedia() { return motion; },
    requestAnimationFrame(callback) { scheduled.set(++id, callback); return id; },
    cancelAnimationFrame(id) { scheduled.delete(id); }
  };
  vm.runInNewContext(source, { document: doc, window: win, JSON, Array, String, Math, Number });
  return { video, chart, reveal, checkpoints, panel, motion, scheduled, layout, nodes };
}

assert.strictEqual(data.tasks.length, 4);
assert.deepStrictEqual(data.tasks.map(task => task.id), ['hang-mug', 'arrange-table', 'flip-and-arrange-shoe', 'pack-battery']);
for (const task of data.tasks) {
  const f = fixture(task);
  const step = () => Number(f.chart.dataset.step);
  const first = task.curve_timeline[0].step;
  assert.strictEqual(step(), first, `${task.task}: initial measured budget is displayed`);
  assert.strictEqual(f.scheduled.size, 0, 'paused videos do not schedule animation frames');
  const denseValues = JSON.parse(f.nodes.find(node => node.dataset.chartSeries === 'dense').dataset.chartPoints);
  const unikeyValues = JSON.parse(f.nodes.find(node => node.dataset.chartSeries === 'unikey').dataset.chartPoints);
  assert.deepStrictEqual(unikeyValues[0], denseValues[0], 'UniKey visually connects to the first Dense Sampling point');
  assert.deepStrictEqual(task.resolution, [1440, 1080]);
  assert.strictEqual(task.videos.length, 1);
  if (task.id === 'flip-and-arrange-shoe') {
    const motionFrames = task.timeline.flatMap(stage => stage.clips).reduce((sum, clip) => {
      const timing = clip.placement_timing;
      assert.strictEqual(timing.speed_ratio, 2);
      assert(Math.abs((timing.frame_count - 1) / task.fps - timing.recorded_duration_seconds / 2) <= 1 / (2 * task.fps));
      return sum + timing.preplacement_frames + timing.frame_count;
    }, 0);
    assert.strictEqual(task.output_motion_frames, motionFrames);
    assert.strictEqual(task.duration, task.frame_count / task.fps);
    assert(task.duration < 20, 'the complete shoe loop must stay below 20 seconds');
    assert(task.timeline.every(stage => stage.clips.length === 1), 'retain one demo at each training step');
  } else {
    assert.strictEqual(task.duration, 12);
    assert.strictEqual(task.frame_count, 360);
  }
  assert.strictEqual(task.playback_mode, 'continuous');
  const originalSource = f.video.src;
  assert(task.series.every(series => series.points.length > task.timeline.length), 'curve samples are independent of video pause counts');
  for (let i = 0; i < task.timeline.length; i++) {
    const stage = task.timeline[i];
    if (task.id === 'flip-and-arrange-shoe') {
      assert(stage.preserve_motion_timing);
      const count = stage.clips.reduce((sum, clip) => sum + clip.end_frame - clip.start_frame + 1, 0);
      assert(Math.abs(stage.end - stage.start - (count + 18) / task.fps) < 1e-9);
    } else {
      assert.strictEqual(stage.end-stage.start, task.id === 'pack-battery' ? 6 : 3);
    }
    const previousStep = i ? task.timeline[i-1].dataset_step : first;
    f.video.currentTime = (stage.start + stage.motion_start) / 2;
    f.video.fire('timeupdate');
    assert(Math.abs(step() - (previousStep + stage.dataset_step) / 2) < .001, 'the chart advances at segment boundaries');
    for (const time of [stage.motion_start+.01, (stage.motion_start+stage.motion_end)/2, stage.end-.01]) {
      f.video.currentTime = time;
      f.video.fire('timeupdate');
      assert.strictEqual(step(), stage.dataset_step, 'the chart holds throughout correction motion');
      for (const point of f.checkpoints) assert.strictEqual(point.attrs.visibility, Number(point.dataset.chartCheckpoint) <= step() + .001 ? 'visible' : 'hidden');
    }
    f.video.currentTime = stage.start; f.video.fire('seeking');
    assert.strictEqual(step(), previousStep, 'seeking back across a segment boundary restores the chart');
  }
  f.video.currentTime = task.duration;
  f.video.ended = true; f.video.fire('ended');
  assert.strictEqual(step(), f.layout.maxStep);
  assert.strictEqual(Number(f.reveal.attrs.width), f.layout.clipWidth);
  assert.strictEqual(f.video.src, originalSource);
  assert.strictEqual(f.video.loadCalls, 0, 'continuous playback never reloads the video');
  f.video.currentTime = 0; f.video.ended = false; f.video.fire('unikey:task-selected');
  assert.strictEqual(step(), first, 'the task picker resets the chart with its video');
  f.video.play();
  assert.strictEqual(f.scheduled.size, 1);
  f.video.pause();
  assert.strictEqual(f.scheduled.size, 0);
  f.motion.matches = true; f.motion.fire('change');
  assert.strictEqual(step(), f.layout.maxStep);
  assert.strictEqual(f.scheduled.size, 0);
  f.motion.matches = false; f.motion.fire('change');
  f.video.error = {}; f.video.fire('error');
  assert.strictEqual(step(), f.layout.maxStep, 'results survive unavailable video');
  const reduced = fixture(task, true);
  assert.strictEqual(Number(reduced.chart.dataset.step), f.layout.maxStep);
  f.chart.fire('unikey:chart-seek', (first + f.layout.maxStep) / 2);
  assert(Math.abs(step() - (first + f.layout.maxStep) / 2) <= .001);
  assert.strictEqual(task.frame_count, task.output_motion_frames + task.opening_hold_frames + task.closing_hold_frames);
  for (const series of task.series) for (const point of series.points) {
    if (point.illustrative) {
      if (task.id === 'pack-battery' && series.id === 'dense' && point.steps === 5000) {
        assert.strictEqual(point.success_rate, .12);
        assert.strictEqual(point.source_measurement.steps, 6000);
      } else {
        assert.strictEqual(point.success_rate, 1);
      }
      assert(!('successes' in point) && !('trials' in point), 'illustrative values have no fabricated trial counts');
      assert(point.source_measurement.successes < point.source_measurement.trials);
    } else assert(point.successes >= 0 && point.successes <= point.trials && point.trials === 100);
  }
}

const hangMug = data.tasks[0];
assert.strictEqual(hangMug.series.find(series => series.id === 'dense').points.length, 19);
assert.strictEqual(hangMug.series.find(series => series.id === 'unikey').points.length, 18);
assert.deepStrictEqual(hangMug.timeline.map(stage => stage.label), ['Dataset Steps: 3K', 'Dataset Steps: 8K', 'Dataset Steps: 14K', 'Dataset Steps: 20K']);
assert(hangMug.sources.source_version.startsWith('v19'), 'the verified Hang Mug CSV is not relabeled as another experiment');
const table = data.tasks[1];
assert.strictEqual(table.axis_label, 'Dataset Steps');
assert.strictEqual(table.timeline.length, 4);
assert(table.timeline.every(stage => stage.label.startsWith('Dataset Steps:')));
assert.strictEqual(table.comparison_policy.first_unikey_100_percent_step, 18000);
const shoe = data.tasks[2];
assert.strictEqual(shoe.timeline.length, 4);
assert.strictEqual(shoe.comparison_policy.first_unikey_100_percent_step, 39000);
assert(shoe.footage_note.includes('illustrative'));
const battery = data.tasks[3];
const batteryFigure = fixture(battery);
const batteryLines = batteryFigure.nodes.map(node => JSON.parse(node.dataset.chartPoints));
for (const points of batteryLines) {
  assert.deepStrictEqual(points[0], [5000, 12], 'both battery lines share the displayed 5K Dense Sampling baseline');
  assert(points[1][0] > points[0][0] && points[1][1] > points[0][1], 'each line rises to the right from the shared point');
}
assert.strictEqual(batteryFigure.layout.minStep, 5000);
assert.strictEqual(battery.curve_timeline[0].step, 5000);
assert.strictEqual(battery.series.find(series => series.id === 'dense').points[0].source_measurement.steps, 6000);
assert.strictEqual(battery.timeline.length, 2);
assert.strictEqual(percent(battery.series.find(series => series.id === 'unikey').points.slice(-1)[0]), 100);
for (const task of data.tasks) {
  const cutoff = task.comparison_policy.first_unikey_100_percent_step;
  if (cutoff !== null) {
    assert(task.series.every(series => series.points.every(point => point.steps <= cutoff)));
    assert(task.curve_timeline.every(point => point.step <= cutoff), 'playback cannot reveal beyond the cutoff');
  }
  assert(task.illustrative_demo && task.progressively_later_corrections_verified);
  const times = task.timeline.map(stage => stage.average_correction_start_seconds);
  assert(times.slice(1).every((time, index) => time > times[index]), 'illustrated batch starts move later');
  for (const stage of task.timeline) {
    const average = stage.batch_start_times_seconds.reduce((a, b) => a + b, 0) / stage.batch_start_times_seconds.length;
    assert(Math.abs(average - stage.average_correction_start_seconds) < 1e-9);
    assert.strictEqual(stage.average_label, `Average Failure Time: ${average.toFixed(2)}s`);
    assert(stage.label.startsWith('Dataset Steps:'));
  }
}
const tableObjects = { spoon: '034_spoon_2', fork: '033_fork_3', bowl: '002_bowl_8' };
const tableReleases = { spoon: 5, fork: 13, bowl: 20 };
const tableMixes = [[11, 3, 1], [3, 10, 2], [2, 10, 3], [1, 3, 11]];
const tableMotions = [['spoon', 'spoon', 'fork'], ['fork', 'fork', 'bowl'],
                      ['fork', 'bowl', 'bowl'], ['spoon', 'fork', 'bowl']];
for (const [index, stage] of table.timeline.entries()) {
  const counts = Object.keys(tableObjects).map(object => stage.overlays.filter(clip => clip.corrected_object === object).length);
  assert.deepStrictEqual(counts, tableMixes[index], 'table batches change from spoon to fork to bowl');
  assert.strictEqual(stage.dominant_object, ['spoon', 'fork', 'fork', 'bowl'][index]);
  assert.deepStrictEqual(stage.clips.map(clip => clip.corrected_object), tableMotions[index]);
  assert.deepStrictEqual(stage.animated_object_sequence, tableMotions[index]);
  assert.strictEqual(new Set(stage.clips.map(clip => clip.key)).size, 3, 'each example is a distinct correction');
  for (const clip of stage.overlays) {
    const objects = clip.visible_bodies.filter(body => Object.values(tableObjects).includes(body));
    assert.deepStrictEqual(objects, [tableObjects[clip.corrected_object]], 'only the corrected task object is visible');
    assert.strictEqual(clip.last_stage, tableReleases[clip.corrected_object], 'stop at this object release');
  }
  const motionCounts = stage.retimed_clips.map(clip => clip.encoded_end_frame - clip.encoded_start_frame);
  assert.deepStrictEqual(motionCounts, index < 3 ? [24, 24, 24] : [13, 13, 46]);
}
const forkMean = stage => {
  const forks = stage.overlays.filter(clip => clip.corrected_object === 'fork');
  return forks.reduce((sum, clip) => sum + clip.correction_start_seconds, 0) / forks.length;
};
assert(forkMean(table.timeline[2]) > forkMean(table.timeline[1]), 'third-segment fork corrections begin later than second-segment corrections');
for (const stage of battery.timeline) for (const clip of stage.clips) assert.strictEqual(clip.occupied_non_target_slots, 11);
for (const task of [table, shoe]) {
  const overlayCount = task === shoe ? 5 : 15;
  assert(task.timeline.every(stage => stage.overlays.length === overlayCount && stage.overlay_count === overlayCount));
  const early = task.timeline.map(stage => stage.overlay_start_distribution[task === table ? 'approach' : 'flipping']);
  const late = task.timeline.map(stage => stage.overlay_start_distribution[task === table ? 'placement' : 'placing']);
  assert(early.slice(1).every((count, i) => count < early[i]));
  assert(late.slice(1).every((count, i) => count > late[i]));
}
assert.deepStrictEqual(shoe.timeline.map(stage => stage.box_orientation_degrees), [0, 90, 0, 90]);
assert.deepStrictEqual(shoe.timeline.map(stage => [stage.overlay_start_distribution.flipping, stage.overlay_start_distribution.placing]),
                       [[4, 1], [3, 2], [1, 4], [0, 5]]);
for (const stage of shoe.timeline) {
  assert.strictEqual(stage.clips.length, 1);
  assert(stage.overlays.some(overlay => overlay.key === stage.clips[0].key), 'the active demo remains one of the five overlays');
  assert(stage.overlays.every(overlay => overlay.display_transform.box_orientation_degrees === stage.box_orientation_degrees));
}
assert(!html.includes('class="round-chart-line" stroke-dasharray'));
assert(!html.includes('data-batch-videos='), 'the page uses one continuous file per task');
assert(!html.includes('data-correction-batch='), 'numeric buttons beneath the videos are removed');
assert(!html.includes('class="round-chart-pause"'), 'no large white pause markers');
assert(!html.includes('Illustrative progression</text>'), 'the chart footer is removed');
for (const match of html.matchAll(/<figure class="automatic-corrections-video"[\s\S]*?<\/figure>/g)) {
  assert(!match[0].includes('<figcaption'), 'no explanatory paragraph under correction panels');
}
assert(!html.includes('n = 100 · 95% bootstrap</text>'), 'illustrative charts do not display statistical confidence claims');
assert.strictEqual((html.match(/data-correction-loop /g) || []).length, 4);
console.log('Correction loop: continuous videos, recorded placement timing, synchronized chart holds, boundary seeking, replay, baseline connectors, reduced motion and fallback passed.');
