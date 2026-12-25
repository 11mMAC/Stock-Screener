import { initializeApp } from 'https://www.gstatic.com/firebasejs/11.6.0/firebase-app.js';
import { getAuth, GoogleAuthProvider, signInWithPopup, signOut, onAuthStateChanged } from 'https://www.gstatic.com/firebasejs/11.6.0/firebase-auth.js';
import {
  getFirestore,
  collection,
  doc,
  setDoc,
  addDoc,
  deleteDoc,
  onSnapshot,
  query,
  where,
  serverTimestamp,
} from 'https://www.gstatic.com/firebasejs/11.6.0/firebase-firestore.js';

export const FIREBASE_CONFIG = {
  apiKey: 'AIzaSyDJBWd_fYOoTcj2EAHXDFSLOdNh_FCgv54',
  authDomain: 'group-stock-screener-club.firebaseapp.com',
  projectId: 'group-stock-screener-club',
  storageBucket: 'group-stock-screener-club.firebasestorage.app',
  messagingSenderId: '852429090694',
  appId: '1:852429090694:web:593fe8d2eb2de474974607',
};

export const CLUB_MEMBERS = [
  { id: 'mike', name: 'Mike', email: 'macugino@gmail.com' },
  { id: 'ben',  name: 'Ben',  email: 'ben.m.cofer@gmail.com' },
  { id: 'matt', name: 'Matt', email: 'richmondmatts@gmail.com' },
  { id: 'joe',  name: 'Joe',  email: 'jcugino57@gmail.com' },
];

export const STANCES = ['Strong Buy', 'Buy', 'Watch', 'Pass'];

const app = initializeApp(FIREBASE_CONFIG);
const auth = getAuth(app);
const db = getFirestore(app);
const provider = new GoogleAuthProvider();
provider.setCustomParameters({ prompt: 'select_account' });

export function memberForEmail(email) {
  const clean = (email || '').trim().toLowerCase();
  if (!clean) return null;
  return CLUB_MEMBERS.find(m => m.email && m.email.toLowerCase() === clean) || null;
}

const state = {
  ready: false,
  user: null,
  member: null,
  authError: '',
  watchlists: Object.fromEntries(CLUB_MEMBERS.map(m => [m.id, new Set()])),
  votesByTicker: {},
};

const listeners = new Set();
let unsubWatchlists = null;
let unsubVotes = null;
let seededInitial = false;

function emit() {
  for (const fn of listeners) {
    try { fn(getClubState()); } catch {}
  }
}

export function getClubState() {
  return state;
}

export function onClubChange(fn) {
  listeners.add(fn);
  fn(state);
  return () => listeners.delete(fn);
}

export function getStarredBy(ticker) {
  return CLUB_MEMBERS.filter(m => state.watchlists[m.id]?.has(ticker));
}

export function summarizeConsensus(ticker) {
  const byMember = state.votesByTicker[ticker] || {};
  const entries = CLUB_MEMBERS.map(m => byMember[m.id]).filter(Boolean);
  const counts = { 'Strong Buy': 0, Buy: 0, Watch: 0, Pass: 0 };
  const targets = [];
  for (const e of entries) {
    if (counts[e.stance] != null) counts[e.stance]++;
    if (Number.isFinite(e.target) && e.target > 0) targets.push(e.target);
  }
  const buyTotal = counts['Strong Buy'] + counts.Buy;
  let label = 'No votes yet';
  let tone = 'neutral';
  if (entries.length) {
    if (buyTotal > entries.length / 2) {
      label = counts['Strong Buy'] >= 2 ? 'Strong Buy' : 'Lean Buy';
      tone = 'good';
    } else if (counts.Pass > entries.length / 2) {
      label = 'Lean Pass';
      tone = 'bad';
    } else {
      label = 'Split / Watch';
      tone = 'warn';
    }
  }
  const avgTarget = targets.length ? targets.reduce((a, b) => a + b, 0) / targets.length : null;
  return { voted: entries.length, counts, label, tone, avgTarget, byMember };
}

function stopRealtime() {
  if (unsubWatchlists) { unsubWatchlists(); unsubWatchlists = null; }
  if (unsubVotes) { unsubVotes(); unsubVotes = null; }
  for (const m of CLUB_MEMBERS) state.watchlists[m.id] = new Set();
  state.votesByTicker = {};
  seededInitial = false;
}

function startRealtime(member) {
  stopRealtime();
  unsubWatchlists = onSnapshot(collection(db, 'watchlists'), snap => {
    const next = Object.fromEntries(CLUB_MEMBERS.map(m => [m.id, new Set()]));
    let hasMyDoc = false;
    snap.forEach(docSnap => {
      const d = docSnap.data();
      if (docSnap.id === member.id) hasMyDoc = true;
      if (next[docSnap.id] && Array.isArray(d.tickers)) {
        next[docSnap.id] = new Set(d.tickers.filter(t => typeof t === 'string' && t));
      }
    });
    state.watchlists = next;
    if (!hasMyDoc && !seededInitial) {
      seededInitial = true;
      let localStars = [];
      try {
        const parsed = JSON.parse(localStorage.getItem('ledgerStars') || '[]');
        if (Array.isArray(parsed)) localStars = parsed.filter(t => typeof t === 'string' && t);
      } catch {}
      if (localStars.length) {
        state.watchlists[member.id] = new Set(localStars);
        saveMyWatchlist(localStars).catch(() => {});
      }
    } else if (hasMyDoc) {
      seededInitial = true;
      try { localStorage.setItem('ledgerStars', JSON.stringify([...state.watchlists[member.id]])); } catch {}
    }
    emit();
  }, err => {
    state.authError = err?.code === 'permission-denied'
      ? 'Firestore rules need to be published for your club emails.'
      : (err?.message || 'Unable to sync watchlists.');
    emit();
  });

  unsubVotes = onSnapshot(collection(db, 'votes'), snap => {
    const map = {};
    snap.forEach(docSnap => {
      const d = docSnap.data();
      if (!d?.ticker || !d?.memberId) return;
      if (!map[d.ticker]) map[d.ticker] = {};
      map[d.ticker][d.memberId] = d;
    });
    state.votesByTicker = map;
    emit();
  }, () => {});
}

onAuthStateChanged(auth, async user => {
  state.ready = true;
  state.authError = '';
  if (!user) {
    state.user = null;
    state.member = null;
    stopRealtime();
    emit();
    return;
  }
  const member = memberForEmail(user.email);
  if (!member) {
    state.user = null;
    state.member = null;
    state.authError = (user.email || 'That account') + ' is not on the 4-person club allowlist.';
    stopRealtime();
    emit();
    try { await signOut(auth); } catch {}
    return;
  }
  state.user = user;
  state.member = member;
  startRealtime(member);
  emit();
});

export async function clubSignIn() {
  state.authError = '';
  emit();
  try {
    await signInWithPopup(auth, provider);
  } catch (err) {
    if (err?.code !== 'auth/popup-closed-by-user') {
      state.authError = err?.message || 'Sign-in failed.';
      emit();
    }
  }
}

export async function clubSignOut() {
  state.authError = '';
  await signOut(auth);
}

export async function saveMyWatchlist(tickers) {
  if (!state.member) return;
  const clean = [...new Set(tickers.filter(t => typeof t === 'string' && /^[A-Z0-9.-]{1,16}$/.test(t)))].slice(0, 300);
  state.watchlists[state.member.id] = new Set(clean);
  try { localStorage.setItem('ledgerStars', JSON.stringify(clean)); } catch {}
  emit();
  await setDoc(doc(db, 'watchlists', state.member.id), {
    memberId: state.member.id,
    name: state.member.name,
    tickers: clean,
    updatedAt: serverTimestamp(),
  });
}

export async function toggleMyStar(ticker) {
  if (!state.member || !ticker) return;
  const set = new Set(state.watchlists[state.member.id] || []);
  if (set.has(ticker)) set.delete(ticker);
  else set.add(ticker);
  await saveMyWatchlist([...set]);
}

export async function saveMyVote(ticker, stance, target) {
  if (!state.member || !ticker || !STANCES.includes(stance)) return;
  const targetNum = Number.isFinite(target) && target > 0 && target <= 10000000 ? target : null;
  await setDoc(doc(db, 'votes', ticker + '__' + state.member.id), {
    ticker,
    memberId: state.member.id,
    name: state.member.name,
    stance,
    target: targetNum,
    updatedAt: serverTimestamp(),
  });
}

export async function clearMyVote(ticker) {
  if (!state.member || !ticker) return;
  await deleteDoc(doc(db, 'votes', ticker + '__' + state.member.id));
}

export function subscribeTickerComments(ticker, onRows) {
  if (!state.member || !ticker) {
    onRows([]);
    return () => {};
  }
  const q = query(collection(db, 'comments'), where('ticker', '==', ticker));
  return onSnapshot(q, snap => {
    const rows = [];
    snap.forEach(docSnap => {
      const d = docSnap.data();
      rows.push({
        id: docSnap.id,
        ...d,
        createdMs: d.createdAt?.toMillis ? d.createdAt.toMillis() : Date.now(),
      });
    });
    rows.sort((a, b) => b.createdMs - a.createdMs);
    onRows(rows);
  }, () => onRows([]));
}

export async function addClubComment(ticker, kind, text) {
  if (!state.member || !ticker) return;
  const clean = (text || '').trim().slice(0, 1000);
  if (!clean) return;
  const validKind = ['bull', 'bear', 'note'].includes(kind) ? kind : 'note';
  await addDoc(collection(db, 'comments'), {
    ticker,
    authorId: state.member.id,
    authorName: state.member.name,
    kind: validKind,
    text: clean,
    createdAt: serverTimestamp(),
  });
}

export async function deleteClubComment(commentId) {
  if (!state.member || !commentId) return;
  await deleteDoc(doc(db, 'comments', commentId));
}
