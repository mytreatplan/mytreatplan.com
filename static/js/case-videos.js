/* Treatment sequence videos on the patient file (epic-clinical-ops 11.15): when a video cannot be
 * played by the browser, show its message and hide the player. A capturing listener on the
 * document, because media errors do not bubble. */
document.addEventListener('error', function (event) {
  var player = event.target;
  if (!player || !player.matches || !player.matches('[data-case-video-player]')) { return; }
  var message = player.parentNode.querySelector('[data-case-video-error]');
  if (message) { message.classList.remove('hidden'); }
  player.classList.add('hidden');
}, true);
