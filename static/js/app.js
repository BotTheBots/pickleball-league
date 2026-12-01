// Confirmation prompts: add data-confirm="Message" to a form or button.
// (Kept in a static file because the Content Security Policy blocks inline JavaScript.)
document.addEventListener("submit", function (e) {
  var form = e.target;
  var button = e.submitter;
  var msg = (button && button.dataset.confirm) || form.dataset.confirm;
  if (msg && !window.confirm(msg)) e.preventDefault();
});
