(function () {
  const current = document.currentScript;
  const base = (current && current.dataset.base) || "../assets/illustrations/";
  const files = {
    mascot: "companion-mascot.jpg",
    roleSet: "companion-role-set.jpg",
    roles: "empty-roles.jpg",
    voiceLogs: "empty-voice-logs.jpg",
    apiUsage: "empty-api-usage.jpg",
  };

  function esc(value) {
    return String(value ?? "").replace(/[&<>"']/g, (s) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;",
    }[s]));
  }

  function src(kind) {
    return `${base}${files[kind] || files.mascot}`;
  }

  function image(kind, alt = "", className = "") {
    const cls = className ? ` class="${esc(className)}"` : "";
    return `<img${cls} src="${src(kind)}" alt="${esc(alt)}" />`;
  }

  function empty(kind, title, desc = "", className = "") {
    const cls = className ? ` xn-empty-art ${esc(className)}` : "xn-empty-art";
    return `<div class="${cls}">${image(kind, title)}<strong>${esc(title)}</strong>${desc ? `<span>${esc(desc)}</span>` : ""}</div>`;
  }

  function avatar(kind = "mascot") {
    return `<div class="xn-avatar-art" aria-hidden="true">${image(kind)}</div>`;
  }

  function header(kind = "mascot") {
    return `<div class="xn-header-art" aria-hidden="true">${image(kind)}</div>`;
  }

  function panel(kind, alt) {
    return `<div class="xn-panel-art">${image(kind, alt)}</div>`;
  }

  window.XiaoNuanIllustrations = { src, image, empty, avatar, header, panel };
}());
