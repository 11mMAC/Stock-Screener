import {
  CLUB_MEMBERS,
  onClubChange,
  getStarredBy,
  summarizeConsensus,
  mountGoogleSignInButton,
  clubSignOut,
  saveMyWatchlist,
} from './club.js';

const authHost = document.getElementById('clubAuth');
const presetsHost = document.getElementById('clubPresets');
const quickSlot = document.getElementById('quickDeepDiveSlot');

if (quickSlot) {
  const form = document.createElement('form');
  form.className = 'quick-dd';
  form.setAttribute('role', 'search');
  form.setAttribute('aria-label', 'Open Deep Dive for any ticker symbol');
  const input = document.createElement('input');
  input.id = 'quickTicker';
  input.type = 'search';
  input.maxLength = 16;
  input.placeholder = 'Any ticker (e.g. SPCX)';
  input.setAttribute('aria-label', 'Enter any ticker symbol for Deep Dive');
  const tipWrap = document.createElement('span');
  tipWrap.className = 'tip-wrap';
  tipWrap.setAttribute('data-tip', 'Open Deep Dive for any ticker symbol, even outside the current screen.');
  tipWrap.append(input);
  const btn = document.createElement('button');
  btn.type = 'submit';
  btn.className = 'quick-dd-btn';
  btn.textContent = 'Deep Dive →';
  form.append(tipWrap, btn);
  form.addEventListener('submit', e => {
    e.preventDefault();
    const sym = input.value.trim().toUpperCase().replace(/[^A-Z0-9.-]/g, '');
    if (sym) location.href = 'research.html?ticker=' + encodeURIComponent(sym);
  });
  quickSlot.append(form);
}

let latestState = null;
let renderedAuthMode = null;

function esc(v) {
  return String(v).replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('"', '&quot;');
}

function renderAuth(state) {
  if (!authHost) return;
  if (!state.ready) return;
  const mode = state.member ? 'in:' + state.member.id : 'out:' + (state.authError || '');
  if (renderedAuthMode === mode) return;
  renderedAuthMode = mode;
  authHost.textContent = '';
  if (state.member) {
    const label = document.createElement('span');
    label.className = 'club-user';
    label.textContent = state.member.name;
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.textContent = 'Sign out';
    btn.onclick = () => clubSignOut();
    authHost.append(label, btn);
  } else {
    const slot = document.createElement('span');
    slot.style.display = 'inline-flex';
    slot.style.alignItems = 'center';
    authHost.append(slot);
    mountGoogleSignInButton(slot, { fallbackText: 'Club Sign In', size: 'medium', text: 'signin_with', theme: 'outline' });
    if (state.authError) {
      const err = document.createElement('small');
      err.className = 'club-auth-err';
      err.textContent = state.authError;
      authHost.append(err);
    }
  }
}

window.__ledgerClub = {
  isSignedIn: () => Boolean(latestState?.member),
  myName: () => latestState?.member?.name || '',
  starCount: ticker => (latestState?.member ? getStarredBy(ticker).length : 0),
  memberHas: (memberId, ticker) => Boolean(latestState?.member && latestState.watchlists[memberId]?.has(ticker)),
  saveStars: tickers => {
    if (latestState?.member) saveMyWatchlist(tickers).catch(() => {});
  },
  rowBadgeHtml: ticker => {
    if (!latestState?.member) return '';
    const watchers = getStarredBy(ticker);
    const cons = summarizeConsensus(ticker);
    if (!watchers.length && !cons.voted) return '';
    const parts = [];
    if (watchers.length) {
      const countCls = watchers.length >= 3 ? 'club-b-hi' : watchers.length === 2 ? 'club-b-mid' : 'club-b-lo';
      parts.push(
        '<span class="club-badge ' + countCls + '" title="Starred by ' + esc(watchers.map(m => m.name).join(', ')) + '">' +
        watchers.length + '/' + CLUB_MEMBERS.length + ' · ' + esc(watchers.map(m => m.name).join(', ')) +
        '</span>'
      );
    }
    if (cons.voted) {
      const toneCls = cons.tone === 'good' ? 'club-b-hi' : cons.tone === 'bad' ? 'club-b-bad' : 'club-b-mid';
      parts.push(
        '<span class="club-badge ' + toneCls + '" title="' + cons.voted + ' of ' + CLUB_MEMBERS.length + ' voted">' +
        esc(cons.label) + ' (' + cons.voted + '/' + CLUB_MEMBERS.length + ')' +
        '</span>'
      );
    }
    return '<div class="club-row-badges">' + parts.join('') + '</div>';
  },
  renderPresets: (scoped, clubFilter, onSelect) => {
    if (!presetsHost) return;
    presetsHost.textContent = '';
    if (!latestState?.member) return;

    const groupCount = scoped.filter(row => getStarredBy(row[0]).length > 0).length;
    const mkBtn = (key, label, count) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'club-preset' + (clubFilter === key ? ' on' : '');
      b.setAttribute('aria-pressed', String(clubFilter === key));
      b.innerHTML = esc(label) + '<span>' + count.toLocaleString() + '</span>';
      b.onclick = () => onSelect(key);
      return b;
    };

    presetsHost.append(mkBtn('group', '★ Group Watchlist', groupCount));
    for (const m of CLUB_MEMBERS) {
      const count = scoped.filter(row => latestState.watchlists[m.id]?.has(row[0])).length;
      presetsHost.append(mkBtn(m.id, m.name + "'s", count));
    }
  },
};

onClubChange(state => {
  latestState = state;
  renderAuth(state);
  if (state.member && typeof window.__ledgerApplyCloudStars === 'function') {
    window.__ledgerApplyCloudStars([...(state.watchlists[state.member.id] || [])]);
  } else if (typeof window.__ledgerClubRefresh === 'function') {
    window.__ledgerClubRefresh();
  }
});
