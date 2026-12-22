"use strict";

// Weather has a separate request and clock. It never delays the bird feed.
window.startWeather = function (
  headers,
  { demo = false, metric = !/^en-US\b/i.test(navigator.language) } = {},
) {
  const sample = {
    at: Math.floor(Date.now() / 1000),
    temperature: 22,
    feels: 23,
    wind: 11,
    direction: 135,
    humidity: 62,
    code: 2,
    day: true,
  };
  const weather = document.createElement("div");
  weather.id = "weather";
  weather.hidden = true;
  weather.innerHTML = `
    <button id="weatherNow" aria-haspopup="dialog" aria-controls="conditions">
      <svg id="weatherIcon" viewBox="0 0 32 32" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"></svg>
      <span id="degrees"></span><span id="sky"></span>
    </button>
    <a id="weatherSource" href="https://open-meteo.com/" target="_blank" rel="noopener noreferrer">Open-Meteo</a>`;
  $("time").before(weather);
  const panel = document.createElement("dialog");
  panel.id = "conditions";
  panel.setAttribute("aria-labelledby", "weatherTitle");
  panel.innerHTML = `
    <div class="line"><h2 id="weatherTitle">Local weather</h2><button id="closeWeather">Done</button></div>
    <div id="reported"></div>
    <div class="line"><strong id="outlook"></strong><button id="units"></button></div>
    <dl>
      <div><dt>Feels like</dt><dd id="feels"></dd></div>
      <div><dt>Wind</dt><dd id="wind"></dd></div>
      <div><dt>Humidity</dt><dd id="humidity"></dd></div>
    </dl>
    <div id="sourceNote">Area estimate from <a href="https://open-meteo.com/" rel="noopener noreferrer" target="_blank">Open-Meteo</a> ·
      <a href="https://creativecommons.org/licenses/by/4.0/" rel="noopener noreferrer" target="_blank">CC BY 4.0</a> · Rounded values</div>`;
  document.body.append(panel);
  if (demo) {
    $("weatherSource").replaceWith(
      Object.assign(document.createElement("small"), {
        id: "weatherSource",
        textContent: "Sample",
      }),
    );
    $("sourceNote").textContent = "Simulated conditions for the offline demo.";
  }
  const button = $("weatherNow");
  button.onclick = () => panel.showModal();
  $("closeWeather").onclick = () => panel.close();
  panel.addEventListener("keydown", (event) => event.stopPropagation());
  let current;
  $("units").onclick = () => {
    metric = !metric;
    render();
  };

  function condition(code, day) {
    if (code === 0 || code === 1)
      return [code ? "Mostly clear" : "Clear", day ? "sun" : "moon"];
    if (code === 2) return ["Partly cloudy", "cloud"];
    if (code === 3) return ["Overcast", "cloud"];
    if (code === 45 || code === 48) return ["Fog", "fog"];
    if (code >= 51 && code <= 55) return ["Drizzle", "rain"];
    if ([56, 57, 66, 67].includes(code)) return ["Freezing rain", "rain"];
    if (code >= 61 && code <= 65) return ["Rain", "rain"];
    if ((code >= 71 && code <= 77) || code === 85 || code === 86)
      return ["Snow", "snow"];
    if (code >= 80 && code <= 82) return ["Showers", "rain"];
    if (code >= 95) return ["Thunderstorm", "storm"];
    return ["Weather", "thermometer"];
  }

  function icon(kind) {
    const cloud =
      '<path d="M8 22a6 6 0 0 1-1-12 9 9 0 0 1 17.5 1A5.5 5.5 0 0 1 24 22Z"/>';
    return {
      sun: '<circle cx="16" cy="16" r="7"/><path d="M16 2v3m0 22v3M2 16h3m22 0h3M6 6l2 2m16 16 2 2M6 26l2-2M24 8l2-2"/>',
      moon: '<path d="M14 3a13 13 0 1 0 15 16A12 12 0 0 1 14 3Z"/>',
      cloud: cloud,
      rain: cloud + '<path d="m10 25-2 4m9-4-2 4m9-4-2 4"/>',
      fog: '<path d="M5 8h20M2 14h20M9 20h21M5 26h18"/>',
      storm: cloud + '<path d="m17 20-4 5h6l-4 5"/>',
      snow: '<path d="M16 2v28M4 9l24 14M4 23 28 9M12 4l4 4 4-4m0 24-4-4-4 4M4 14l5-2-1-5m16 18-1-5 5-2M4 18l5 2-1 5M24 7l-1 5 5 2"/>',
      thermometer:
        '<path d="M12 19V7a4 4 0 0 1 8 0v12a6 6 0 1 1-8 0ZM16 13v12"/>',
    }[kind];
  }

  function render() {
    if (!current) return;
    const age = Date.now() / 1000 - current.at;
    if (!demo && (age >= 7200 || age < -60)) {
      weather.hidden = true;
      panel.close();
      current = null;
      return;
    }
    const [sky, kind] = condition(current.code, current.day);
    const temp = (c) =>
      metric ? Math.round(c) + "°C" : Math.round(c * 1.8 + 32) + "°F";
    const speed = Math.round(current.wind * (metric ? 1 : 1 / 1.609344));
    const from = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"][
      Math.round(current.direction / 45) % 8
    ];
    const time = new Date(current.at * 1000).toLocaleTimeString([], {
      hour: "numeric",
      minute: "2-digit",
    });
    const old = !demo && age >= 1800;
    $("weatherIcon").innerHTML = icon(kind);
    $("degrees").textContent = temp(current.temperature);
    $("sky").textContent = old ? "As of " + time : sky;
    button.setAttribute(
      "aria-label",
      "Weather · " + $("degrees").textContent + " · " + $("sky").textContent,
    );
    $("reported").textContent = demo
      ? "Sample weather"
      : (old ? "Last available · " : "Conditions at ") + time;
    $("outlook").textContent = temp(current.temperature) + " · " + sky;
    $("feels").textContent = temp(current.feels);
    $("wind").textContent = speed
      ? from + " " + speed + (metric ? " km/h" : " mph")
      : "Calm";
    $("humidity").textContent = Math.round(current.humidity) + "%";
    $("units").textContent = metric ? "Use °F" : "Use °C";
    weather.hidden = false;
  }

  async function refresh() {
    if (document.hidden) return;
    try {
      const response = await fetch("weather", {
        headers,
        cache: "no-store",
        mode: "same-origin",
        credentials: "omit",
        redirect: "error",
        signal: AbortSignal.timeout(6500),
      });
      if (!response.ok) return;
      const data = await response.json();
      if (
        [
          "at",
          "temperature",
          "feels",
          "wind",
          "direction",
          "humidity",
          "code",
        ].every((k) => Number.isFinite(data[k]))
      )
        current = data;
    } catch {
      // Retain the last timestamped estimate only until it expires.
    } finally {
      render();
    }
  }
  if (demo) {
    current = sample;
    render();
  } else {
    refresh();
    setInterval(refresh, 300000);
    setInterval(render, 30000);
    document.addEventListener("visibilitychange", () => {
      render();
      if (!document.hidden) refresh();
    });
  }
};
