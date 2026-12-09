// Seul script du panel (la CSP interdit tout script inline) : confirmation avant l'envoi d'un mail.
document.addEventListener("submit", (e) => {
  const msg = e.target.dataset.confirmer;
  if (msg && !confirm(msg)) e.preventDefault();
});
