// Calendrier du panel : FullCalendar 5 (local), dates « murales » de Paris affichées telles quelles (timeZone UTC).
(() => {
  const el = document.getElementById('calendrier');
  if (!el) return;

  const donnees = document.getElementById('evenements-donnees');
  const evenements = JSON.parse(donnees ? donnees.textContent : '[]').map((e) => ({
    ...e,
    // « fait » et « annulé » ne se déplacent pas
    editable: !['fait', 'annule'].includes(e.statut),
  }));

  // Date FullCalendar (mode UTC) -> 'YYYY-MM-DDTHH:MM' (heure murale)
  const fmt = (d) => d.toISOString().slice(0, 16);
  const quand = (d) => d.toLocaleString('fr-FR', { timeZone: 'UTC', dateStyle: 'full', timeStyle: 'short' });

  const cal = new FullCalendar.Calendar(el, {
    timeZone: 'UTC',
    now: el.dataset.maintenant,
    locale: 'fr',
    firstDay: 1,
    initialView: matchMedia('(max-width: 700px)').matches ? 'listWeek' : 'timeGridWeek',
    headerToolbar: { left: 'prev,next today', center: 'title', right: 'dayGridMonth,timeGridWeek,timeGridDay,listWeek' },
    slotMinTime: '07:00:00',
    slotMaxTime: '21:00:00',
    nowIndicator: true,
    height: 'auto',
    editable: true,
    selectable: true,
    events: evenements,
    eventClassNames: (arg) => [`type-${arg.event.extendedProps.type}`, `statut-${arg.event.extendedProps.statut}`],

    // Créneau (ou jour) sélectionné -> formulaire de création ; un jour entier vaut 09:00-10:00
    select: (info) => {
      const jour = info.startStr.slice(0, 10);
      const debut = info.allDay ? `${jour}T09:00` : fmt(info.start);
      const fin = info.allDay ? `${jour}T10:00` : fmt(info.end);
      location.href = `/calendrier/nouveau?debut=${encodeURIComponent(debut)}&fin=${encodeURIComponent(fin)}`;
    },

    // Déplacement / redimensionnement : confirmation puis POST du formulaire caché
    eventDrop: (info) => deplacer(info),
    eventResize: (info) => deplacer(info),
  });

  function deplacer(info) {
    const e = info.event;
    if (e.allDay) return info.revert(); // pas de journée entière dans ce panel
    const fin = e.end || new Date(e.start.getTime() + 3600000); // sans fin : +1 h
    if (!confirm(`Déplacer « ${e.title} » au ${quand(e.start)} ?`)) return info.revert();
    const f = document.getElementById('deplacer');
    f.elements.n.value = e.id;
    f.elements.debut.value = fmt(e.start);
    f.elements.fin.value = fmt(fin);
    f.submit();
  }

  // Filtres par type : on masque les événements, sans recharger
  const filtrer = () => {
    const coches = new Set([...document.querySelectorAll('.filtre-type:checked')].map((c) => c.value));
    cal.getEvents().forEach((e) => e.setProp('display', coches.has(e.extendedProps.type) ? 'auto' : 'none'));
  };
  document.querySelectorAll('.filtre-type').forEach((c) => c.addEventListener('change', filtrer));

  cal.render();
  filtrer();
})();
