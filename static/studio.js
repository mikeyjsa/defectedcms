document.querySelectorAll('form[data-confirm]').forEach(form => {
  form.addEventListener('submit', event => {
    if (!window.confirm(form.dataset.confirm)) event.preventDefault();
  });
});
document.querySelector('[data-copy]')?.addEventListener('focus', event => event.target.select());
document.querySelectorAll('input[name=start]').forEach(start => {
  start.addEventListener('change', () => {
    const end = start.form.elements.end;
    if (!end.value || end.value < start.value) end.value = start.value;
  });
});
document.querySelectorAll('[data-cash-chart]').forEach(chart => {
  const select = chart.querySelector('[data-chart-select]');
  if (!select) return;
  const groups = chart.querySelectorAll('[data-chart-group]');
  const showSelection = () => {
    groups.forEach(group => { group.hidden = group.dataset.chartGroup !== select.value; });
  };
  select.closest('label').hidden = false;
  select.addEventListener('change', showSelection);
  showSelection();
});
const randFormat = new Intl.NumberFormat('en-ZA', {style:'currency',currency:'ZAR'});
document.querySelectorAll('[data-expense-total]').forEach(output => {
  const form = output.form;
  const quantity = form.elements.quantity;
  const unitCost = form.elements.unit_cost;
  function updateTotal() {
    if (!quantity.value || !unitCost.value || !quantity.validity.valid || !unitCost.validity.valid) {
      output.value = '—';
      return;
    }
    const scaledQuantity = BigInt(Math.round(quantity.valueAsNumber * 1000));
    const cents = BigInt(Math.round(unitCost.valueAsNumber * 100));
    output.value = randFormat.format(Number((scaledQuantity * cents + 500n) / 1000n) / 100);
  }
  quantity.addEventListener('input', updateTotal);
  unitCost.addEventListener('input', updateTotal);
  updateTotal();
});
document.querySelectorAll('[data-linked-prediction]').forEach(hint => {
  const select = hint.closest('form').elements.forecast_id;
  select.addEventListener('change', () => {
    const {predictedTotal, predictedUnits} = select.selectedOptions[0].dataset;
    hint.hidden = !predictedTotal;
    hint.textContent = predictedTotal ? 'Predicted total: ' + predictedTotal + (predictedUnits ? ' (' + predictedUnits + ')' : '') : '';
  });
});

const chatDialog = document.querySelector('#studio-chat');
const chatToggle = document.querySelector('[data-chat-toggle]');
if (chatDialog && chatToggle && typeof chatDialog.showModal === 'function') {
  const content = chatDialog.querySelector('[data-chat-content]');
  const status = chatDialog.querySelector('[data-chat-status]');
  const badge = chatToggle.querySelector('[data-chat-badge]');
  const drafts = new Map();
  let view = 'chat';
  let peer;
  let generation = 0;
  let loading = false;
  let sending = false;
  let reading = false;
  let timer;

  const notify = text => {
    status.textContent = text;
    status.hidden = !text;
  };
  const updateBadge = count => {
    badge.textContent = count;
    badge.hidden = Number(count) === 0;
    chatToggle.setAttribute('aria-label', 'Studio inbox, ' + count + ' open items and alerts');
  };
  const atBottom = feed => !feed || feed.scrollHeight - feed.scrollTop - feed.clientHeight < 35;
  const composer = () => content.querySelector('.chat-compose textarea');
  const rememberDraft = () => {
    if (view === 'chat' && peer && composer()) drafts.set(peer, composer().value);
  };
  const post = async data => {
    const response = await fetch(content.dataset.post, {method:'POST', body:data});
    if (!response.ok || !response.headers.get('content-type')?.includes('application/json')) {
      throw new Error('Chat request failed');
    }
    return response.json();
  };
  async function markRead() {
    const meta = content.querySelector('[data-chat-meta]');
    if (reading || !chatDialog.open || document.hidden || sending || view !== 'chat' ||
        !meta || meta.dataset.through === '0' || !atBottom(content.querySelector('[data-chat-feed]'))) return;
    reading = true;
    const through = meta.dataset.through;
    const payload = new URLSearchParams({csrf:content.dataset.csrf, panel:'1', action:'read_thread',
      peer:meta.dataset.peer, through});
    try {
      const {count} = await post(payload);
      if (content.contains(meta)) {
        meta.dataset.through = '0';
        updateBadge(count);
      }
    } catch {
      // The next refresh can retry without changing the message history.
    } finally {
      reading = false;
    }
  }
  async function load({refresh = false, focusComposer = false, scrollToLatest = false} = {}) {
    if (refresh && (loading || sending || !chatDialog.open || document.hidden)) return;
    const requestNumber = ++generation;
    loading = true;
    const params = new URLSearchParams({view});
    if (peer) params.set('peer', peer);
    try {
      const response = await fetch(content.dataset.url + '?' + params, {cache:'no-store'});
      if (!response.ok) throw new Error('Chat did not load');
      const fragment = document.createElement('template');
      fragment.innerHTML = await response.text();
      const meta = fragment.content.querySelector('[data-chat-meta]');
      if (!meta) throw new Error('Chat did not load');
      if (requestNumber !== generation || !chatDialog.open) return;
      const oldFeed = content.querySelector('[data-chat-feed]');
      const newFeed = fragment.content.querySelector('[data-chat-feed]');
      const followLatest = atBottom(oldFeed);
      peer = meta.dataset.peer;
      updateBadge(meta.dataset.count);
      if (refresh && oldFeed && newFeed) {
        if (view === 'chat' || !oldFeed.contains(document.activeElement)) {
          if (oldFeed.innerHTML !== newFeed.innerHTML) {
            const previousTop = oldFeed.scrollTop;
            oldFeed.replaceChildren(...newFeed.childNodes);
            oldFeed.scrollTop = view === 'chat' && followLatest ? oldFeed.scrollHeight : previousTop;
          }
        }
        content.querySelector('[data-chat-meta]')?.replaceWith(meta);
        const currentSelect = content.querySelector('[data-chat-peer]');
        const incomingSelect = fragment.content.querySelector('[data-chat-peer]');
        if (currentSelect && incomingSelect && document.activeElement !== currentSelect &&
            currentSelect.innerHTML !== incomingSelect.innerHTML) {
          currentSelect.replaceChildren(...incomingSelect.childNodes);
          currentSelect.value = peer;
        }
      } else {
        content.replaceChildren(fragment.content);
        if (composer()) {
          composer().value = drafts.get(peer) || '';
          if (focusComposer) composer().focus();
        }
        const feed = content.querySelector('[data-chat-feed]');
        if (feed && (view === 'chat' || scrollToLatest)) feed.scrollTop = feed.scrollHeight;
      }
      if (!refresh) notify('');
      markRead();
    } catch {
      if (requestNumber === generation && !refresh) notify('Could not load the inbox. Close it and try again.');
    } finally {
      if (requestNumber === generation) loading = false;
    }
  }
  chatToggle.setAttribute('aria-haspopup', 'dialog');
  chatToggle.setAttribute('aria-controls', 'studio-chat');
  chatToggle.addEventListener('click', event => {
    event.preventDefault();
    if (chatDialog.open) return;
    chatDialog.showModal();
    notify('Loading inbox…');
    load();
    timer = window.setInterval(() => load({refresh:true}), 8000);
  });
  chatDialog.addEventListener('close', () => {
    rememberDraft();
    clearInterval(timer);
    generation++;
    loading = false;
    chatToggle.focus();
  });
  chatDialog.addEventListener('click', event => {
    const tab = event.target.closest('[data-chat-tab]');
    if (tab && tab.dataset.chatTab !== view && !sending) {
      rememberDraft();
      view = tab.dataset.chatTab;
      chatDialog.querySelectorAll('[data-chat-tab]').forEach(button =>
        button.setAttribute('aria-pressed', String(button === tab)));
      notify('Loading…');
      content.replaceChildren();
      load();
    }
    if (event.target === chatDialog) {
      const bounds = chatDialog.getBoundingClientRect();
      if (event.clientX < bounds.left || event.clientX > bounds.right ||
          event.clientY < bounds.top || event.clientY > bounds.bottom) chatDialog.close();
    }
  });
  content.addEventListener('change', event => {
    if (event.target.matches('[data-chat-peer]') && !sending) {
      rememberDraft();
      peer = event.target.value;
      load();
    }
  });
  content.addEventListener('scroll', event => {
    if (event.target.matches('[data-chat-feed]')) markRead();
  }, true);
  content.addEventListener('submit', async event => {
    if (!event.target.matches('[data-chat-form]')) return;
    event.preventDefault();
    if (sending || loading) return;
    const form = event.target;
    if (form.elements.kind?.value === 'Reminder' && !form.elements.due.value) {
      notify('Choose a due date for this reminder.');
      form.elements.due.focus();
      return;
    }
    const payload = new FormData(form);
    if (payload.has('body') && !payload.get('body').trim()) {
      notify('Enter a message or task before sending.');
      return;
    }
    const button = form.querySelector('button');
    const sentMessage = form.matches('.chat-compose');
    const recipient = payload.get('recipient');
    sending = true;
    button.disabled = true;
    try {
      const {count} = await post(payload);
      updateBadge(count);
      if (sentMessage) {
        drafts.delete(recipient);
        form.reset();
      }
      sending = false;
      if (chatDialog.open) await load({focusComposer:sentMessage});
    } catch {
      notify('Could not save. Check your connection and try again.');
    } finally {
      sending = false;
      button.disabled = false;
    }
  });
}

function openLinkedDetails() {
  const anchor = window.location.hash.slice(1);
  if (!anchor) return;
  const target = document.getElementById(anchor);
  const disclosure = target?.matches('details') ? target : target?.querySelector('[data-open-for-anchor]');
  if (disclosure) disclosure.open = true;
}
openLinkedDetails();
window.addEventListener('hashchange', openLinkedDetails);

document.querySelectorAll('[data-staff-select]').forEach(select => {
  const form = select.form;
  const title = form.elements.name;
  const quantity = form.elements.quantity;
  const unitCost = form.elements.unit_cost;
  const label = form.querySelector('[data-quantity-label]');
  let suggestedTitle = '';
  select.addEventListener('change', () => {
    const {name, position, rate, basis} = select.selectedOptions[0].dataset;
    label.textContent = basis === 'Hourly' ? 'Hours' : 'Quantity';
    if (!name || !rate) return;
    const nextTitle = name + ' · ' + position;
    if (!title.value || title.value === suggestedTitle) title.value = nextTitle;
    suggestedTitle = nextTitle;
    if (Array.from(form.elements.category.options).some(option => option.value === 'Staff')) {
      form.elements.category.value = 'Staff';
    }
    if (basis === 'Once-off') quantity.value = '1';
    unitCost.value = rate;
    unitCost.dispatchEvent(new Event('input'));
  });
});
