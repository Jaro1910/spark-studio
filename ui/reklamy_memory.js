(function () {
  const root = document.getElementById('reklamy-memory');
  if (!root) return;
  const { el } = ReklamyUI;
  let open = false;
  let openView = false;

  const currentCard = () => {
    const t = document.querySelector('#tabs-reklamy .tab--active');
    return t && /^k\d+$/.test(t.dataset.tab) ? t.dataset.tab : '';
  };

  async function load() {
    const episodeId = getCurrentPodcastId();
    root.innerHTML = '';
    if (!episodeId || getCurrentPipelineMode() !== 'reklamy') return;
    let data;
    try { data = await Api.reklamyMemory(episodeId); } catch { return; }
    const active = data.notes.filter(n => n.active).length;
    const box = el('details', { open });
    box.style.cssText = 'margin:8px 16px;padding:8px 12px;border:1px solid var(--border,#30363d);border-radius:8px;';
    box.addEventListener('toggle', () => { open = box.open; });
    box.appendChild(el('summary', { innerHTML:
      `<b>Pamięć odcinka</b> — Twoje uwagi dla modeli: ${active} aktywnych${data.enabled ? '' : ' · <span class="tag tag--warn">wyłączona w configu</span>'}` }));
    box.appendChild(el('div', { className: 'field-hint', textContent:
      'Uwagi obowiązują modele w każdej kolejnej karcie (np. „tuba jest czarna”, „zawsze pokazuj logo na tubie”, „bez humoru”). ' +
      'Modele widzą też kartę odcinka i dziennik tego, co ustalono.' }));

    const add = el('div', { className: 'btn-row' });
    const ta = el('textarea', { rows: 2, placeholder: 'Nowa uwaga dla modeli…' });
    ta.style.cssText = 'flex:1;min-width:280px;font-family:inherit;';
    const btn = el('button', { className: 'btn btn--primary', textContent: 'Dodaj uwagę' });
    btn.addEventListener('click', async () => {
      if (!ta.value.trim()) return;
      try { await Api.reklamyMemoryAdd(episodeId, ta.value, currentCard()); toast('Dodano uwagę.', 'ok'); load(); } catch (err) { toastError(err); }
    });
    add.append(ta, btn);
    box.appendChild(add);

    data.notes.slice().reverse().forEach(n => {
      const row = el('div', { className: 'btn-row' });
      row.style.alignItems = 'center';
      const cb = el('input', { type: 'checkbox', checked: !!n.active, title: 'aktywna = modele ją stosują' });
      cb.addEventListener('change', async () => {
        try { await Api.reklamyMemorySet(episodeId, n.id, { active: cb.checked }); load(); } catch (err) { toastError(err); }
      });
      const txt = el('span', { textContent: n.text });
      if (!n.active) txt.style.cssText = 'opacity:.5;text-decoration:line-through;';
      const meta = el('span', { className: 'field-hint', textContent: `${n.card ? `karta ${n.card.slice(1)} · ` : ''}${n.at}` });
      const del = el('button', { className: 'btn', textContent: 'Usuń' });
      del.addEventListener('click', async () => {
        if (!confirm('Usunąć tę uwagę?')) return;
        try { await Api.reklamyMemorySet(episodeId, n.id, { delete: true }); load(); } catch (err) { toastError(err); }
      });
      row.append(cb, txt, meta, del);
      box.appendChild(row);
    });

    const view = el('details', { open: openView });
    view.addEventListener('toggle', () => { openView = view.open; });
    const idx = data.index && data.index.chunks
      ? `indeks materiałów: ${data.index.chunks} kawałków (${escapeHtml(data.index.model)}, ${escapeHtml(data.index.built_at)})`
      : 'indeks materiałów: brak — powstaje przy przeliczeniu karty 3';
    view.appendChild(el('summary', { innerHTML: `Co wiedzą modele · ${idx}` }));
    const pre = (text) => {
      const p = el('pre', { textContent: text });
      p.style.cssText = 'white-space:pre-wrap;font-size:12px;max-height:320px;overflow:auto;background:var(--bg-2,#0d1117);padding:8px;border-radius:6px;';
      return p;
    };
    view.appendChild(el('div', { className: 'field-hint', textContent: 'Karta odcinka (na żywo):' }));
    view.appendChild(pre(data.brief));
    view.appendChild(el('div', { className: 'field-hint', textContent: `Dziennik (${data.journal.length} ostatnich wpisów):` }));
    view.appendChild(pre(data.journal.map(e => `${e.at} [${e.card}] ${e.text}`).join('\n') || '(pusty)'));
    box.appendChild(view);
    root.appendChild(box);
  }

  document.getElementById('podcast-select').addEventListener('change', () => setTimeout(load, 50));
  document.getElementById('tabs-reklamy').addEventListener('click', () => setTimeout(load, 50));
  document.getElementById('pipeline-mode-select').addEventListener('change', () => setTimeout(load, 300));
  window.ReklamyMemory = { reload: load };
})();
