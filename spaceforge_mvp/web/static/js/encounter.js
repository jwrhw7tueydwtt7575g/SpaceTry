/* Pinned offline ephemeris. Only the server computes physical quantities. */
(() => {
  "use strict";
  const { $, el, button, api, number } = SF;
  const content = $("studyContent");
  const svg = (name, attrs) => {
    const node = document.createElementNS("http://www.w3.org/2000/svg", name);
    for (const [key, value] of Object.entries(attrs))
      node.setAttribute(key, value);
    return node;
  };
  function render(data) {
    const samples = data.samples;
    const metrics = el("dl", "flyby-metrics");
    const time = (s) =>
      new Date((21 * 3600 + 1800 + s) * 1000).toISOString().slice(11, 22);
    for (const [key, value] of [
      ["Closest to Earth center", number(data.range_km, 2) + " km"],
      ["Time of closest approach", time(data.tca_s) + " TDB"],
      ["Relative speed", number(data.speed_km_s, 4) + " km/s"],
    ]) {
      const cell = el("div");
      cell.append(el("dt", "small", key), el("dd", "", value));
      metrics.append(cell);
    }
    const chart = svg("svg", {
      viewBox: "0 0 640 162",
      role: "img",
      "aria-label":
        "Earth-center distance by minute from 21:30 to 22:00 TDB. Use the slider to inspect samples.",
    });
    const max = Math.max(...samples.map((s) => s.range_km));
    const x = (i) => 10 + (620 * i) / (samples.length - 1);
    const y = (s) =>
      150 - (138 * (s.range_km - data.range_km)) / (max - data.range_km);
    for (const height of [12, 81, 150])
      chart.append(
        svg("path", { d: "M10 " + height + " H630", stroke: "#35455a" }),
      );
    chart.append(
      svg("polyline", {
        points: samples.map((s, i) => x(i) + "," + y(s)).join(" "),
        fill: "none",
        stroke: "#72d8ff",
        "stroke-width": 3,
      }),
    );
    const marker = svg("circle", { r: 6, fill: "#ff863d" });
    chart.append(marker);
    const slider = el("input");
    slider.type = "range";
    slider.min = 0;
    slider.max = samples.length - 1;
    slider.value = Math.round(data.tca_s / 60);
    slider.setAttribute("aria-label", "Inspect one-minute Horizons samples");
    const readout = el("output");
    slider.oninput = () => {
      const i = Number(slider.value),
        sample = samples[i];
      marker.setAttribute("cx", x(i));
      marker.setAttribute("cy", y(sample));
      readout.textContent =
        time(sample.elapsed_s).slice(0, 5) +
        " TDB · " +
        number(sample.range_km, 2) +
        " km · " +
        number(sample.speed_km_s, 4) +
        " km/s · Earth-only model error " +
        number(sample.position_error_m, 2) +
        " m";
      slider.setAttribute("aria-valuetext", readout.textContent);
    };
    slider.oninput();
    const detail = el("details");
    detail.append(
      el("summary", "", "Methods, uncertainties and data identity"),
      el(
        "p",
        "",
        "CAD 3σ distance interval " +
          data.cad_3sigma_km.map((v) => number(v, 2)).join(" – ") +
          " km. Interpolation change with 120 s spacing " +
          number(data.cadence_difference_m, 4) +
          " m.",
      ),
      ...data.assumptions.map((note) => el("p", "small", note)),
      el("p", "small", "Fixture SHA-256 · " + data.fixture_sha256),
    );
    const download = button(
      "Download study JSON",
      () => {
        const url = URL.createObjectURL(
          new Blob([JSON.stringify(data, null, 2)], {
            type: "application/json",
          }),
        );
        const a = el("a");
        a.download = "apophis-220.json";
        a.href = url;
        a.click();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
      },
      "secondary",
    );
    content.replaceChildren(
      metrics,
      el("h3", "", "Distance from Earth center · km"),
      chart,
      el("span","small","21:30 – 22:00 TDB · plotted range "+number(data.range_km,1)+" – "+number(max,1)+" km"),
      slider,
      readout,
      el("h3", "", "Model comparison"),
      el(
        "p",
        "",
        "The interpolated track differs from the JPL close-approach table by " +
          number(data.range_difference_m, 1) +
          " m. Both use the same orbit solution.",
      ),
      el(
        "p",
        "",
        "A point-mass Earth model started at the first vector differs from Horizons by up to " +
          number(data.max_position_error_m, 2) +
          " m over 30 minutes.",
      ),
      detail,
      download,
    );
  }
  SF.openEncounter = async () => {
    const dialog = $("flybyStudy");
    if (!dialog.open) dialog.showModal();
    content.textContent = "Reading local JPL vectors…";
    try {
      render(await api("/api/studies/apophis"));
    } catch (error) {
      content.textContent = error.message;
    }
  };
  $("studyOpen").onclick = SF.openEncounter;
})();
