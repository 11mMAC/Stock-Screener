import {
  CLUB_MEMBERS,
  STANCES,
  onClubChange,
  getStarredBy,
  summarizeConsensus,
  mountGoogleSignInButton,
  clubSignOut,
  toggleMyStar,
  saveMyVote,
  clearMyVote,
  subscribeTickerComments,
  addClubComment,
  deleteClubComment,
} from './club.js';

const ticker = (new URLSearchParams(location.search).get('ticker') || '').trim().toUpperCase();
const authHost = document.getElementById('ddClubAuth');
const cardHost = document.getElementById('clubConsensus');

let latestComments = [];
let unsubComments = null;
let subscribedMemberId = null;
let renderedAuthKey = null;
let renderedCardSignedOutKey = null;

function el(tag, props = {}, children = []) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v == null || v === false) continue;
    if (k === 'className') node.className = v;
    else if (k === 'text') node.textContent = v;
    else if (k.startsWith('on') && typeof v === 'function') node.addEventListener(k.slice(2).toLowerCase(), v);
    else node.setAttribute(k, v === true ? '' : String(v));
  }
  for (const child of (Array.isArray(children) ? children : [children])) {
    if (child != null && child !== false) node.append(typeof child === 'string' ? document.createTextNode(child) : child);
  }
  return node;
}

function pillClass(tone) {
  if (tone === 'good') return 'gov-pill gov-pill-buy';
  if (tone === 'bad') return 'gov-pill gov-pill-sell';
  return 'gov-pill';
}

function renderAuthBar(state) {
  if (!authHost) return;
  if (!state.ready) return;
  const key = state.member ? 'in:' + state.member.id : 'out';
  if (renderedAuthKey === key) return;
  renderedAuthKey = key;
  authHost.textContent = '';
  if (state.member) {
    authHost.append(
      el('span', { className: 'gov-pill', style: 'margin-right:8px', text: 'Club: ' + state.member.name }),
      el('button', { type: 'button', className: 'club-btn', text: 'Sign out', onClick: () => clubSignOut() })
    );
  } else {
    const slot = el('span', { style: 'display:inline-flex;align-items:center' });
    authHost.append(slot);
    mountGoogleSignInButton(slot, { fallbackClass: 'club-btn club-btn-primary', fallbackText: 'Club Sign In (Google)', size: 'medium', text: 'signin_with', theme: 'outline' });
  }
}

function renderConsensusCard(state) {
  if (!cardHost || !ticker) return;
  cardHost.hidden = false;

  if (!state.member) {
    const key = 'out:' + (state.authError || '');
    if (renderedCardSignedOutKey === key) return;
    renderedCardSignedOutKey = key;
    cardHost.textContent = '';
    const slot = el('div', { style: 'margin-top:8px' });
    cardHost.append(
      el('h2', { text: 'Group Consensus · ' + ticker }),
      el('p', {
        className: 'gov-sub',
        text: 'Private 4-person consensus board (Mike, Ben, Matt, Joe). Sign in with Google to view group watchlists, cast your Buy / Watch / Pass vote, and post Bull/Bear notes.',
      }),
      slot,
      state.authError ? el('p', { className: 'club-err', text: state.authError }) : null
    );
    mountGoogleSignInButton(slot, { fallbackClass: 'club-btn club-btn-primary', fallbackText: 'Sign in with Google', size: 'large', text: 'signin_with', theme: 'outline' });
    return;
  }
  renderedCardSignedOutKey = null;
  cardHost.textContent = '';

  const me = state.member;
  const starredBy = getStarredBy(ticker);
  const isMine = state.watchlists[me.id]?.has(ticker);
  const cons = summarizeConsensus(ticker);
  const myVote = cons.byMember[me.id] || {};

  // Header row with Star toggle
  const header = el('div', { style: 'display:flex;flex-wrap:wrap;justify-content:space-between;align-items:flex-start;gap:12px;margin-bottom:8px' }, [
    el('div', {}, [
      el('div', { style: 'display:flex;flex-wrap:wrap;align-items:center;gap:10px' }, [
        el('h2', { style: 'margin:0', text: 'Group Consensus · ' + ticker }),
        el('span', { className: pillClass(cons.tone), text: cons.label }),
      ]),
      el('p', {
        className: 'gov-note',
        text: starredBy.length
          ? 'Starred by ' + starredBy.length + '/' + CLUB_MEMBERS.length + ' members: ' + starredBy.map(m => m.name).join(', ')
          : 'Not on any member\'s watchlist yet.',
      }),
    ]),
    el('button', {
      type: 'button',
      className: isMine ? 'club-btn club-btn-primary' : 'club-btn',
      text: isMine ? '★ On ' + me.name + '\'s Watchlist' : '☆ Add to ' + me.name + '\'s Watchlist',
      onClick: () => toggleMyStar(ticker),
    }),
  ]);

  // 4 Summary KPI cards
  const summaryGrid = el('div', { className: 'insights' }, [
    el('div', { className: 'insight' }, [
      el('small', { text: 'Group Watchlist' }),
      el('strong', { text: starredBy.length + ' of ' + CLUB_MEMBERS.length + ' starred' }),
      el('small', { text: starredBy.length ? starredBy.map(m => m.name).join(', ') : 'None yet' }),
    ]),
    el('div', { className: 'insight' }, [
      el('small', { text: 'Votes Cast' }),
      el('strong', { text: cons.voted + ' of ' + CLUB_MEMBERS.length + ' voted' }),
      el('small', { text: (cons.counts['Strong Buy'] + cons.counts.Buy) + ' Buy · ' + cons.counts.Watch + ' Watch · ' + cons.counts.Pass + ' Pass' }),
    ]),
    el('div', { className: 'insight' }, [
      el('small', { text: 'Avg Target Entry' }),
      el('strong', { text: cons.avgTarget ? '$' + cons.avgTarget.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : '—' }),
      el('small', { text: cons.avgTarget ? 'Average across members' : 'No target prices set yet' }),
    ]),
    el('div', { className: 'insight' }, [
      el('small', { text: 'Group Discussion' }),
      el('strong', { text: latestComments.length + ' post' + (latestComments.length === 1 ? '' : 's') }),
      el('small', { text: 'Bull, Bear & notes' }),
    ]),
  ]);

  // 4-Person Roll Call
  const rollCall = el('div', { className: 'club-roll' }, CLUB_MEMBERS.map(m => {
    const mv = cons.byMember[m.id];
    const hasStar = state.watchlists[m.id]?.has(ticker);
    const stTone = !mv ? 'neutral' : (mv.stance === 'Strong Buy' || mv.stance === 'Buy') ? 'good' : mv.stance === 'Pass' ? 'bad' : 'warn';
    return el('div', { className: 'club-member' + (m.id === me.id ? ' is-me' : '') }, [
      el('div', { className: 'club-member-head' }, [
        el('strong', { text: m.name + (m.id === me.id ? ' (You)' : '') }),
        el('span', { className: 'gov-role', style: 'display:inline;color:' + (hasStar ? '#b47400' : 'var(--muted)'), text: hasStar ? '★ Starred' : '☆' }),
      ]),
      el('div', {}, [el('span', { className: pillClass(stTone), text: mv ? mv.stance : 'Not voted yet' })]),
      el('span', {
        className: 'gov-role',
        text: mv && Number.isFinite(mv.target) ? 'Target entry: $' + mv.target.toLocaleString(undefined, { maximumFractionDigits: 2 }) : 'No target set',
      }),
    ]);
  }));

  // Your Vote controls
  const targetInput = el('input', {
    type: 'number',
    step: 'any',
    min: '0',
    placeholder: 'e.g. 160',
    className: 'club-target-input',
    'aria-label': 'Target entry price in USD',
  });
  if (Number.isFinite(myVote.target)) targetInput.value = String(myVote.target);

  const voteStatus = el('span', { className: 'gov-role', text: 'Syncs live for all 4 members' });
  const submitVote = async stance => {
    const parsedTarget = parseFloat(targetInput.value);
    voteStatus.textContent = 'Saving…';
    try {
      await saveMyVote(ticker, stance, Number.isFinite(parsedTarget) && parsedTarget > 0 ? parsedTarget : null);
      voteStatus.textContent = 'Saved!';
    } catch (err) {
      voteStatus.textContent = err?.message || 'Save failed';
    }
  };

  const voteBox = el('div', { className: 'club-vote-box' }, [
    el('div', { style: 'display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:8px' }, [
      el('strong', { text: 'Your Vote (' + me.name + ')' }),
      voteStatus,
    ]),
    el('div', { className: 'club-vote-row' }, [
      ...STANCES.map(st => el('button', {
        type: 'button',
        className: myVote.stance === st ? 'club-btn club-btn-primary' : 'club-btn',
        text: st,
        onClick: () => submitVote(st),
      })),
      el('span', { className: 'gov-role', style: 'display:inline;margin-left:auto', text: 'Target entry $' }),
      targetInput,
      el('button', {
        type: 'button',
        className: 'club-btn club-btn-primary',
        text: 'Save target',
        onClick: () => submitVote(myVote.stance || 'Watch'),
      }),
      myVote.stance
        ? el('button', { type: 'button', className: 'club-btn', text: 'Clear', onClick: () => clearMyVote(ticker) })
        : null,
    ]),
  ]);

  // Shared Bull / Bear / Discussion
  const commentListEl = el('div', { className: 'club-comment-list' }, latestComments.length
    ? latestComments.map(c => {
        const tagText = c.kind === 'bull' ? 'Bull' : c.kind === 'bear' ? 'Bear / Risk' : 'Note';
        const tagCls = c.kind === 'bull' ? 'gov-pill gov-pill-buy' : c.kind === 'bear' ? 'gov-pill gov-pill-sell' : 'gov-pill';
        return el('div', { className: 'club-comment' }, [
          el('div', { style: 'display:flex;align-items:flex-start;gap:10px;min-width:0' }, [
            el('span', { className: tagCls, text: tagText }),
            el('div', {}, [
              el('strong', { text: (c.authorName || 'Member') + ': ' }),
              el('span', { text: c.text || '' }),
            ]),
          ]),
          c.authorId === me.id
            ? el('button', { type: 'button', className: 'club-del', text: 'Delete', onClick: () => deleteClubComment(c.id) })
            : null,
        ]);
      })
    : [el('div', { className: 'gov-empty', text: 'No group comments on ' + ticker + ' yet. Post the first Bull or Bear point below!' })]
  );

  const kindSel = el('select', { 'aria-label': 'Comment type' }, [
    el('option', { value: 'bull', text: 'Bull case' }),
    el('option', { value: 'bear', text: 'Bear / Risk' }),
    el('option', { value: 'note', text: 'General note' }),
  ]);
  const textInput = el('input', { type: 'text', maxlength: '1000', placeholder: 'Add a bull point, bear risk, or question for the group…', 'aria-label': 'Comment text' });
  const postBtn = el('button', {
    type: 'button',
    className: 'club-btn club-btn-primary',
    text: 'Post',
    onClick: async () => {
      const txt = textInput.value.trim();
      if (!txt) return;
      postBtn.disabled = true;
      try {
        await addClubComment(ticker, kindSel.value, txt);
        textInput.value = '';
      } finally {
        postBtn.disabled = false;
      }
    },
  });
  textInput.addEventListener('keydown', e => { if (e.key === 'Enter') postBtn.click(); });

  cardHost.append(
    header,
    state.authError ? el('p', { className: 'club-err', text: state.authError }) : null,
    summaryGrid,
    rollCall,
    voteBox,
    el('h3', { style: 'margin:18px 0 6px;font-size:1.1rem', text: 'Group Bull / Bear & Discussion' }),
    commentListEl,
    el('div', { className: 'club-comment-form' }, [kindSel, textInput, postBtn])
  );
}

onClubChange(state => {
  renderAuthBar(state);
  if (state.member && ticker && subscribedMemberId !== state.member.id) {
    if (unsubComments) unsubComments();
    subscribedMemberId = state.member.id;
    unsubComments = subscribeTickerComments(ticker, rows => {
      latestComments = rows;
      renderConsensusCard(state);
    });
  } else if (!state.member && unsubComments) {
    unsubComments();
    unsubComments = null;
    subscribedMemberId = null;
    latestComments = [];
  }
  renderConsensusCard(state);
});
