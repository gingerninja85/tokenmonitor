const state = { data: null };
const $ = (id) => document.getElementById(id);
const fmt = new Intl.NumberFormat();

function formatTokens(n) {
  if (typeof n !== 'number') return '—';
  if (n >= 1_000_000_000) return `${(n / 1_000_000_000).toFixed(2)}B`;
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}K`;
  return fmt.format(n);
}

function formatDuration(seconds) {
  if (typeof seconds !== 'number' || !Number.isFinite(seconds)) return '—';
  seconds = Math.max(0, Math.floor(seconds));
  const d = Math.floor(seconds / 86400);
  seconds -= d * 86400;
  const h = Math.floor(seconds / 3600);
  seconds -= h * 3600;
  const m = Math.floor(seconds / 60);
  const s = seconds - m * 60;
  if (d > 0) return `${d}d ${h}h ${m}m`;
  if (h > 0) return `${h}h ${m}m ${s}s`;
  if (m > 0) return `${m}m ${s}s`;
  return `${s}s`;
}

function resetCountdown(windowInfo) {
  if (typeof windowInfo?.resetAt === 'number') {
    return Math.max(0, windowInfo.resetAt - Math.floor(Date.now() / 1000));
  }
  return windowInfo?.resetAfterSeconds;
}

function stateCopy(data) {
  if (!data?.ok) return ['Error', data?.error || 'Could not read AI usage.'];
  const accounts = data.accounts || [];
  const errored = accounts.filter(a => !a.ok).map(a => a.name);
  if (errored.length) return ['Partial error', `${errored.join(', ')} could not be fetched.`];
  const critical = accounts.filter(a => a.state === 'critical').map(a => a.name);
  if (critical.length) return ['Critical', `${critical.join(', ')} has a reached or high usage window.`];
  const warning = accounts.filter(a => a.state === 'warning').map(a => a.name);
  if (warning.length) return ['Getting low', `${warning.join(', ')} is above the warning threshold.`];
  return ['Healthy', 'Tracked AI credentials are comfortably under warning thresholds.'];
}

function renderStatus(data) {
  const card = $('status-card');
  card.className = `status-card ${data?.ok ? (data.state || 'ok') : 'error'}`;
  const [label, detail] = stateCopy(data);
  $('state-label').textContent = label;
  $('state-detail').textContent = detail;
  $('refresh-status').textContent = data?.ok ? 'live' : 'error';
  $('refresh-status').className = `pill ${data?.ok ? 'muted' : ''}`;
}

function windowMarkup(w) {
  const used = typeof w.usedPercent === 'number' ? w.usedPercent : 0;
  const countdown = resetCountdown(w);
  return `
    <article class="mini-window ${w.level || 'ok'}" data-reset-at="${typeof w.resetAt === 'number' ? w.resetAt : ''}">
      <div class="window-head compact">
        <div>
          <div class="window-name">${w.name}</div>
          <span class="pill">${w.level === 'ok' ? 'OK' : String(w.level).toUpperCase()}</span>
        </div>
        <div class="percent">${used}%</div>
      </div>
      <div class="progress" aria-label="${used}% used"><span style="width:${Math.min(100, Math.max(0, used))}%"></span></div>
      <div class="window-meta">
        <span>Remaining<strong>${typeof w.remainingPercent === 'number' ? `${w.remainingPercent}%` : '—'}</strong></span>
        <span>Resets in<strong class="countdown">${formatDuration(countdown)}</strong></span>
        <span>Window<strong>${formatDuration(w.windowSeconds)}</strong></span>
        <span>Reset time<strong>${w.resetAtIso ? new Date(w.resetAtIso).toLocaleString() : '—'}</strong></span>
      </div>
    </article>
  `;
}

function renderAccounts(data) {
  const root = $('windows');
  root.innerHTML = '';
  for (const account of data.accounts || []) {
    const card = document.createElement('article');
    card.className = `account-card ${account.ok ? account.state : 'critical'}`;
    if (!account.ok) {
      card.innerHTML = `
        <header class="account-head">
          <div><p class="eyebrow">AI credential</p><h2>${account.name}</h2></div>
          <span class="pill">ERROR</span>
        </header>
        <p class="error-text">${account.error || 'Could not fetch this account.'}</p>
      `;
      root.appendChild(card);
      continue;
    }
    card.innerHTML = `
      <header class="account-head">
        <div>
          <p class="eyebrow">AI credential</p>
          <h2>${account.name}</h2>
          <p>${account.account?.allowed === false ? 'AI reports this credential is not currently allowed.' : 'AI is available for this credential.'}</p>
        </div>
        <span class="pill">${account.account?.planType || 'plan unknown'}</span>
      </header>
      <div class="account-windows">
        ${(account.windows || []).map(windowMarkup).join('')}
      </div>
      <div class="account-metrics">
        <span>Reset credits<strong>${account.resetCredits?.availableCount ?? '—'}</strong></span>
        <span>Lifetime<strong>${formatTokens(account.tokenStats?.lifetimeTokens)}</strong></span>
        <span>Peak daily<strong>${formatTokens(account.tokenStats?.peakDailyTokens)}</strong></span>
        <span>Status<strong>${account.account?.limitReached ? 'Limit reached' : String(account.state || 'ok')}</strong></span>
      </div>
    `;
    root.appendChild(card);
  }
}

function primaryAccount(data) {
  return (data.accounts || []).find(a => a.ok) || null;
}

function renderMetrics(data) {
  const a = primaryAccount(data);
  $('reset-credits').textContent = a?.resetCredits?.availableCount ?? '—';
  $('plan-type').textContent = a?.account?.planType || '—';
  $('lifetime-tokens').textContent = formatTokens(a?.tokenStats?.lifetimeTokens);
  $('peak-daily').textContent = formatTokens(a?.tokenStats?.peakDailyTokens);
}

function renderBars(data) {
  const account = primaryAccount(data);
  const buckets = account?.tokenStats?.dailyUsageBuckets || [];
  const root = $('bars');
  root.innerHTML = '';
  if (!buckets.length) {
    root.textContent = 'No daily token buckets returned yet.';
    return;
  }
  const max = Math.max(...buckets.map(b => b.tokens || 0), 1);
  for (const b of buckets) {
    const wrap = document.createElement('div');
    wrap.className = 'bar-wrap';
    const height = Math.max(4, Math.round(((b.tokens || 0) / max) * 150));
    const date = new Date(`${b.start_date}T00:00:00`);
    wrap.title = `${b.start_date}: ${fmt.format(b.tokens || 0)} tokens`;
    wrap.innerHTML = `
      <span class="bar-value">${formatTokens(b.tokens)}</span>
      <span class="bar" style="height:${height}px"></span>
      <span class="bar-label">${date.toLocaleDateString(undefined, { month: 'short', day: 'numeric' })}</span>
    `;
    root.appendChild(wrap);
  }
}

function render(data) {
  state.data = data;
  renderStatus(data);
  if (data?.ok) {
    renderAccounts(data);
    renderMetrics(data);
    renderBars(data);
    $('last-updated').textContent = `Last updated ${new Date(data.fetchedAt).toLocaleString()}`;
  } else {
    $('windows').innerHTML = `<article class="account-card critical"><h2>Fetch failed</h2><p>${data?.error || 'Unknown error'}</p></article>`;
    $('last-updated').textContent = `Last failed ${new Date(data?.fetchedAt || Date.now()).toLocaleString()}`;
  }
}

function renderChangelog(events) {
  const root = $('changelog');
  if (!root) return;
  root.innerHTML = '';
  const latest = [...(events || [])].reverse().slice(0, 12);
  if (!latest.length) {
    root.innerHTML = '<p class="empty-state">No dips recorded yet. Leave tokenmonitor running; dips will appear after remaining usage decreases between refreshes.</p>';
    return;
  }
  for (const event of latest) {
    const row = document.createElement('article');
    row.className = `changelog-item ${event.level || 'ok'}`;
    const when = event.observed_at ? new Date(event.observed_at).toLocaleString() : 'Unknown time';
    const delta = typeof event.change_percent === 'number' ? `${event.change_percent}%` : '—';
    row.innerHTML = `
      <div>
        <strong>${event.provider_name || event.provider_id || 'Provider'}</strong>
        <span>${event.window_name || 'usage window'} · ${when}</span>
      </div>
      <div class="change-numbers">
        <span>${event.previous_remaining_percent ?? '—'}% → ${event.remaining_percent ?? '—'}%</span>
        <b>${delta}</b>
      </div>
    `;
    root.appendChild(row);
  }
}

async function refreshChangelog() {
  try {
    const response = await fetch('/api/changelog?limit=50', { cache: 'no-store' });
    const events = await response.json();
    renderChangelog(events);
  } catch (err) {
    renderChangelog([]);
  }
}

async function refresh() {
  $('refresh-status').textContent = 'refreshing…';
  try {
    const response = await fetch('/api/usage', { cache: 'no-store' });
    const data = await response.json();
    render(data);
    await refreshChangelog();
  } catch (err) {
    render({ ok: false, error: String(err), fetchedAt: new Date().toISOString() });
  }
}

function tickCountdowns() {
  document.querySelectorAll('.mini-window').forEach(card => {
    const resetAt = Number(card.dataset.resetAt);
    const target = card.querySelector('.countdown');
    if (!target || !Number.isFinite(resetAt) || resetAt <= 0) return;
    target.textContent = formatDuration(resetAt - Math.floor(Date.now() / 1000));
  });
}

$('refresh-now').addEventListener('click', refresh);
refresh();
setInterval(refresh, 60_000);
setInterval(tickCountdowns, 1000);
