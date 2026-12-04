// Confirmation prompts: add data-confirm="Message" to a form or button.
// (Kept in a static file because the Content Security Policy blocks inline JavaScript.)
document.addEventListener("submit", function (e) {
  var form = e.target;
  var button = e.submitter;
  var msg = (button && button.dataset.confirm) || form.dataset.confirm;
  if (msg && !window.confirm(msg)) e.preventDefault();
});

// Sign-up: the gender question only applies to player accounts.
(function () {
  var radios = document.querySelectorAll('input[name="account_type"]');
  var block = document.querySelector(".player-only");
  if (!radios.length || !block) return;
  function sync() {
    var checked = document.querySelector('input[name="account_type"]:checked');
    block.hidden = !!checked && checked.value !== "player";
  }
  radios.forEach(function (r) { r.addEventListener("change", sync); });
  sync();
})();

// Competition tabs scroll sideways on phones. After a page loads, center the active tab
// (e.g. "Standings") so it's visible instead of hidden off to the right.
(function () {
  var tabs = document.querySelector(".tabs");
  var active = tabs && tabs.querySelector("a.active");
  if (!active || tabs.scrollWidth <= tabs.clientWidth) return;
  var target = active.offsetLeft - (tabs.clientWidth - active.offsetWidth) / 2;
  tabs.scrollLeft = Math.max(0, Math.min(target, tabs.scrollWidth - tabs.clientWidth));
})();

// Schedule: "Expand all" / "Collapse all" for the time-slot groups.
(function () {
  var btn = document.querySelector("[data-toggle-slots]");
  if (!btn) return;
  var groups = document.querySelectorAll("details.slot-group");
  function allOpen() {
    return Array.prototype.every.call(groups, function (d) { return d.open; });
  }
  function label() { btn.textContent = allOpen() ? "Collapse all" : "Expand all"; }
  btn.addEventListener("click", function () {
    var open = !allOpen();
    groups.forEach(function (d) { d.open = open; });
    label();
  });
  groups.forEach(function (d) { d.addEventListener("toggle", label); });
  label();
})();
