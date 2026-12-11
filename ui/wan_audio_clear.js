function buildWanAudioClearCard(container, phase, getEpisodeId, { idPrefix } = {}) {
  const pref = idPrefix || `clear-${phase.toLowerCase()}`;
  const card = makeCard(`Usuń wyniki kroku ${phase}`);
  card.appendChild(Object.assign(document.createElement('div'), {
    className: 'field-hint',
    textContent: 'Czyści wyniki tego kroku dla całego odcinka. Pole '
      + '"kandydat" zawęża do jednego. Nieodwracalne — pyta o potwierdzenie.',
  }));

  const row = document.createElement('div');
  row.className = 'btn-row';
  row.innerHTML = `
    <input type="text" id="${pref}-cand" placeholder="kandydat (puste = wszyscy)"
           style="max-width:220px">
    <button class="btn" id="${pref}-btn"
            style="background:#8b1e1e;color:#fff;border-color:#8b1e1e">Usuń wyniki ${phase}</button>
    <span id="${pref}-status" class="field-hint"></span>`;
  card.appendChild(row);
  container.appendChild(card);

  const candInput = card.querySelector(`#${pref}-cand`);
  const btn = card.querySelector(`#${pref}-btn`);
  const status = card.querySelector(`#${pref}-status`);
  let armed = false;
  let armTimer = null;

  function disarm() {
    armed = false;
    btn.textContent = `Usuń wyniki ${phase}`;
    btn.style.background = '#8b1e1e';
    if (armTimer) { clearTimeout(armTimer); armTimer = null; }
  }

  btn.addEventListener('click', async () => {
    const episodeId = getEpisodeId();
    if (!episodeId) { toastError(new Error('Najpierw wybierz odcinek.')); return; }

    if (!armed) {
      armed = true;
      btn.textContent = 'Na pewno? Kliknij ponownie';
      btn.style.background = '#c0392b';
      armTimer = setTimeout(disarm, 4000);
      return;
    }
    disarm();

    const cand = candInput.value.trim();
    setBusy(btn, true, 'Usuwam…');
    try {
      const res = await Api.wanAudioClearPhase(episodeId, phase,
        cand ? { candidate_id: cand } : {});
      const r = res.removed || {};
      status.textContent = `Usunięto: pliki ${r.files || 0}, foldery `
        + `${r.dirs || 0}, pola ${r.fields || 0}.`;
      toast(`Wyniki ${phase} usunięte.`, 'ok');
    } catch (err) {
      toastError(err);
    } finally {
      setBusy(btn, false);
    }
  });

  return card;
}
