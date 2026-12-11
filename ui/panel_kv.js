(function () {
  const container = document.getElementById('panel-kv');
  const { el } = AdsUI;
  let episodeId = null;
  let data = null;
  let root = null;

  function collect() {
    root.querySelectorAll('[data-seg]').forEach(row => {
      for (const v of data.videos) {
        const s = v.segments.find(x => x.id === row.dataset.seg);
        if (!s) continue;
        s.description = row.querySelector('[data-k="description"]').value.trim();
        s.demonstrates = row.querySelector('[data-k="demonstrates"]').value.trim();
        s.product_visible = row.querySelector('[data-k="product_visible"]').checked;
        s.usable = row.querySelector('[data-k="usable"]').checked;
      }
    });
  }

  function renderData() {
    root.innerHTML = '';
    if (!data) {
      root.appendChild(el('div', { className: 'panel-empty', textContent: 'Brak analizy — wgraj nagrania w K0 i uruchom KV.' }));
      return;
    }
    for (const v of data.videos || []) {
      const card = makeCard(`${v.file.split('/').pop()} · ${v.duration_s} s · fragmentów: ${(v.segments || []).length}`);
      if (v.summary) card.appendChild(el('div', { className: 'field-hint', textContent: `Całe nagranie: ${v.summary}` }));
      const actions = el('div', { className: 'btn-row' });
      const redo = el('button', { className: 'btn', textContent: 'Przelicz to nagranie przy następnym KV' });
      actions.appendChild(redo);
      card.appendChild(actions);
      redo.addEventListener('click', async () => {
        collect();
        data.videos = data.videos.filter(x => x.file !== v.file);
        try { data = await Api.adsArtifactSet(episodeId, 'footage', data); toast('Nagranie zostanie przeliczone przy następnym KV.', 'ok'); renderData(); }
        catch (err) { toastError(err); }
      });
      for (const s of v.segments || []) {
        const row = el('div', { className: 'card' });
        row.dataset.seg = s.id;
        const img = (k) => `<img src="${Api.adsFootageFrameUrl(episodeId, s.frames[k])}" alt="" loading="lazy"
          style="width:32%;height:120px;object-fit:cover;background:#000;">`;
        row.innerHTML = `
          <div class="btn-row"><strong>${escapeHtml(s.id)}</strong>
            <span class="field-hint">${s.start.toFixed(1)}–${s.end.toFixed(1)} s (${s.duration} s) · ${escapeHtml(s.quality || '?')}</span></div>
          <div style="display:flex;gap:2%;">${img('start')}${img('mid')}${img('end')}</div>
          <div class="field"><label>Opis</label><textarea data-k="description" rows="2">${escapeHtml(s.description)}</textarea></div>
          <div class="field"><label>Co demonstruje (trafi do K1 jako fakt do potwierdzenia)</label>
            <input type="text" data-k="demonstrates" value="${escapeHtml(s.demonstrates)}"></div>
          <div class="btn-row">
            <label class="checkbox-row"><input type="checkbox" data-k="product_visible" ${s.product_visible ? 'checked' : ''}> widać produkt</label>
            <label class="checkbox-row"><input type="checkbox" data-k="usable" ${s.usable ? 'checked' : ''}> nadaje się do reklamy</label>
          </div>`;
        card.appendChild(row);
      }
      root.appendChild(card);
    }
    const row = el('div', { className: 'btn-row' });
    const save = el('button', { className: 'btn btn--primary', textContent: 'Zapisz' });
    row.appendChild(save);
    root.appendChild(row);
    save.addEventListener('click', async () => {
      collect();
      setBusy(save, true, 'Zapis…');
      try { data = await Api.adsArtifactSet(episodeId, 'footage', data); toast('Zapisano.', 'ok'); renderData(); }
      catch (err) { toastError(err); } finally { setBusy(save, false); }
    });
  }

  async function load() { data = await Api.adsArtifactGet(episodeId, 'footage').catch(() => null); renderData(); }

  async function render() {
    if (!episodeId) { AdsUI.emptyEpisode(container); return; }
    container.innerHTML = '';
    container.appendChild(await AdsUI.modelsCard(episodeId, [['KV_vlm', 'VLM — opis fragmentów']], 'Model KV'));
    container.appendChild(AdsUI.runCard({
      episodeId, phase: 'KV', title: 'KV — Analiza nagrań produktu', onDone: load,
      help: 'Model ogląda całe nagranie naraz (klatka co sekundę, arkusze z czasem) i sam dzieli je na zdarzenia '
        + 'tam, gdzie zmienia się akcja. Już przeanalizowane nagrania są pomijane (analizy starą metodą liczą się '
        + 'od nowa). Uruchom przed K1, żeby fakty z nagrań trafiły do briefu.',
    }));
    root = el('div');
    container.appendChild(root);
    await load();
  }

  registerPanel('kv', {
    onShow: (id) => { episodeId = id || null; render(); },
    onPodcastChange: (id) => { episodeId = id || null; if (container.classList.contains('panel--active')) render(); },
  });
})();
