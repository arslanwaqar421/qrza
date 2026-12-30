// Load test for the planned capacity (docs/load-test.md). Run through run.sh.
//
// Three scenarios: `browse` (dashboard, home and expense list, one looping user
// each), `settle` (record a payment, then confirm it) and `create` (expenses at a
// constant arrival rate). Every virtual user signs in as a different seeded user.

import { check, sleep } from 'k6';
import exec from 'k6/execution';
import http from 'k6/http';
import { SharedArray } from 'k6/data';
import { Counter, Rate, Trend } from 'k6/metrics';

const PROFILES = {
  full: { users: 500, settlers: 20, rate: 20, ramp: 120, duration: 300, think: 10 },
  smoke: { users: 6, settlers: 2, rate: 2, ramp: 10, duration: 30, think: 2 },
};
const profile = PROFILES[__ENV.PROFILE || 'full'];
const setting = (name, fallback) => Number(__ENV[name] || fallback);
const USERS = setting('USERS', profile.users);
const RATE = setting('RATE', profile.rate);
const RAMP = setting('RAMP', profile.ramp); // seconds
const DURATION = setting('DURATION', profile.duration); // seconds at full load
const THINK = setting('THINK_SECONDS', profile.think); // mean pause between reads
const SETTLERS = Math.min(profile.settlers, USERS - 1);
const BASE_URL = `${__ENV.BASE_URL || 'http://api:8000'}/api/v1`;
// Access tokens live 15 minutes; refresh well before.
const REFRESH_AFTER_MS = 12 * 60 * 1000;

// Reading a SharedArray element copies it into the VU, so each workspace is its
// own element: one holding the whole manifest runs k6 out of memory.
const manifest = () => JSON.parse(open(__ENV.MANIFEST));
const workspaces = new SharedArray('workspaces', () => manifest().workspaces);
const credentials = new SharedArray('credentials', () => {
  const { password, category_id } = manifest();
  return [{ password, category_id }];
});

const READS = ['dashboard', 'home', 'expense_list'];
const WRITES = ['expense_create', 'settlement_record', 'settlement_confirm'];
const OPS = [...READS, ...WRITES];

const duration = new Trend('lt_duration', true);
const requests = new Counter('lt_requests');
const unexpected = new Rate('lt_unexpected');
const rejected = new Counter('lt_rejected'); // 429 and 503, by route

// Sign-in happens during the ramp, so it is measured over the whole run.
const selector = (op) => (op === 'sign_in' || op === 'refresh' ? `op:${op}` : `op:${op},phase:steady`);

const thresholds = {
  'lt_unexpected{phase:steady}': ['rate<0.01'],
  lt_rejected: ['count>=0'],
};
for (const op of [...OPS, 'sign_in', 'refresh']) {
  const target = READS.includes(op) ? ['p(95)<300'] : WRITES.includes(op) ? ['p(95)<500'] : ['p(95)>=0'];
  thresholds[`lt_duration{${selector(op)}}`] = target;
  thresholds[`lt_requests{${selector(op)}}`] = ['count>=0'];
  thresholds[`lt_unexpected{${selector(op)}}`] = [op === 'sign_in' ? 'rate>=0' : 'rate<0.01'];
  for (const status of [429, 503]) {
    thresholds[`lt_rejected{route:${op},status:${status}}`] = ['count>=0'];
  }
}

export const options = {
  discardResponseBodies: false,
  summaryTrendStats: ['p(50)', 'p(95)', 'p(99)', 'max'],
  thresholds,
  scenarios: {
    browse: {
      executor: 'ramping-vus',
      exec: 'browse',
      startVUs: 0,
      stages: [
        { duration: `${RAMP}s`, target: USERS - SETTLERS },
        { duration: `${DURATION}s`, target: USERS - SETTLERS },
      ],
      gracefulRampDown: '10s',
    },
    settle: {
      executor: 'ramping-vus',
      exec: 'settle',
      startVUs: 0,
      stages: [
        { duration: `${RAMP}s`, target: SETTLERS },
        { duration: `${DURATION}s`, target: SETTLERS },
      ],
      gracefulRampDown: '10s',
    },
    create: {
      executor: 'constant-arrival-rate',
      exec: 'create',
      rate: RATE,
      timeUnit: '1s',
      startTime: `${RAMP}s`,
      duration: `${DURATION}s`,
      preAllocatedVUs: Math.max(2, RATE * 2),
      maxVUs: Math.max(10, RATE * 10),
    },
  },
};

// ------------------------------------------------------------------ requests

const phase = () => (exec.instance.currentTestRunDuration >= RAMP * 1000 ? 'steady' : 'ramp');

// One address per signed-in user, so the per-IP limits see many clients.
const address = (n) => `10.${(n >> 16) & 255}.${(n >> 8) & 255}.${n & 255}`;

function send(op, method, path, body, session, expected, headers = {}) {
  const tags = { op, phase: phase(), name: op };
  const all = {
    'Content-Type': 'application/json',
    'X-Forwarded-For': session.ip,
    ...headers,
  };
  if (session.access) all.Authorization = `Bearer ${session.access}`;
  const response = http.request(method, `${BASE_URL}${path}`, body && JSON.stringify(body), {
    headers: all,
    tags,
    // Nothing reads what the GETs answer, so k6 need not hold it.
    responseType: method === 'GET' ? 'none' : 'text',
  });
  duration.add(response.timings.duration, tags);
  requests.add(1, tags);
  const ok = response.status === expected;
  unexpected.add(!ok, tags);
  if (response.status === 429 || response.status === 503) {
    rejected.add(1, { route: op, status: String(response.status) });
  }
  check(response, { [`${op} is ${expected}`]: () => ok });
  if (!ok && exec.vu.iterationInScenario < 3) {
    console.warn(`${op}: ${response.status} ${String(response.body).slice(0, 300)}`);
  }
  return ok && method !== 'GET' ? response.json() : null;
}

function signIn(email, ipNumber) {
  const session = { ip: address(ipNumber) };
  const body = send('sign_in', 'POST', '/auth/login', { email, password: credentials[0].password }, session, 200);
  if (!body) return null;
  return { ...session, access: body.access_token, refresh: body.refresh_token, since: Date.now() };
}

function fresh(session) {
  if (Date.now() - session.since < REFRESH_AFTER_MS) return session;
  const body = send(
    'refresh', 'POST', '/auth/refresh', { refresh_token: session.refresh },
    { ip: session.ip }, 200,
  );
  if (!body) return session;
  return { ...session, access: body.access_token, refresh: body.refresh_token, since: Date.now() };
}

// The VU's own user: spread over the workspaces first, so no two VUs share one.
// The last 14 members of each workspace (7 pairs) are left to the settle scenario.
function me() {
  const n = exec.vu.idInTest - 1;
  const workspace = workspaces[n % workspaces.length];
  const index = Math.floor(n / workspaces.length) % (workspace.members.length - 2 * workspace.settlements.length);
  return { workspace, user: workspace.members[index], n };
}

let session = null; // this VU's tokens

function signedIn() {
  const { user, n } = me();
  session = session ? fresh(session) : signIn(user.email, n + 1);
  if (!session) sleep(5);
  return session;
}

// ------------------------------------------------------------------ scenarios

export function browse() {
  if (!signedIn()) return;
  const { workspace } = me();
  const base = `/workspaces/${workspace.id}`;
  send('dashboard', 'GET', `${base}/dashboard`, null, session, 200);
  send('home', 'GET', '/me/home', null, session, 200);
  send('expense_list', 'GET', `${base}/expenses`, null, session, 200);
  sleep(THINK * (0.5 + Math.random()));
}

const sample = (list, size) => {
  const copy = list.slice();
  for (let i = 0; i < size; i += 1) {
    const j = i + Math.floor(Math.random() * (copy.length - i));
    [copy[i], copy[j]] = [copy[j], copy[i]];
  }
  return copy.slice(0, size);
};

// Split `total` whole units into `n` parts; the last takes the remainder.
const parts = (total, n) => {
  const each = Math.floor(total / n);
  return Array.from({ length: n }, (_, i) => (i === n - 1 ? total - each * (n - 1) : each));
};

const METHODS = ['equal', 'exact', 'percentage', 'shares'];

function split(method, people, cents) {
  const amounts = parts(cents, people.length);
  const percents = parts(100 * 10000, people.length);
  return people.map((user_id, i) => {
    if (method === 'exact') return { user_id, amount: (amounts[i] / 100).toFixed(2) };
    if (method === 'percentage') return { user_id, percent: (percents[i] / 10000).toFixed(4) };
    if (method === 'shares') return { user_id, shares: String(1 + (i % 3)) };
    return { user_id };
  });
}

export function create() {
  if (!signedIn()) return;
  const { workspace, user } = me();
  const n = exec.scenario.iterationInTest;
  const method = METHODS[n % METHODS.length];
  // One in ten is a 50-person expense, over all four methods.
  const large = Math.floor(n / METHODS.length) % 10 === 0;
  const mine = workspace.groups.filter((g) => g.members.includes(user.id));
  const group = large ? mine[0] : mine[n % mine.length];
  const size = large ? group.members.length : 2 + (n % 7);
  const others = sample(group.members.filter((id) => id !== user.id), size - 1);
  const cents = 100000 + Math.floor(Math.random() * 900000);
  const amount = (cents / 100).toFixed(2);
  send(
    'expense_create', 'POST', `/workspaces/${workspace.id}/groups/${group.id}/expenses`,
    {
      title: `Load test ${n}`,
      category_id: credentials[0].category_id,
      expense_date: new Date().toISOString().slice(0, 10),
      amount: { amount, currency: 'PKR' },
      payers: [{ user_id: user.id, amount }],
      split: { method, participants: split(method, [user.id, ...others], cents) },
    },
    session, 201,
  );
}

let pair = null; // the settle VU's debtor and creditor sessions

export function settle() {
  // Alternates policies: even workspaces complete at once, odd ones wait. VUs
  // that share a workspace take different pairs, so no two sign in as one user.
  const n = exec.vu.idInTest - 1;
  const workspace = workspaces[n % workspaces.length];
  const round = Math.floor(n / workspaces.length) % workspace.settlements.length;
  const { debt_id, debtor, creditor } = workspace.settlements[round];
  if (!pair) {
    const email = (id) => workspace.members.find((m) => m.id === id).email;
    const payer = signIn(email(debtor), 100000 + n * 2);
    const recipient = signIn(email(creditor), 100001 + n * 2);
    if (!payer || !recipient) {
      sleep(5);
      return;
    }
    pair = { payer, recipient };
  }
  pair = { payer: fresh(pair.payer), recipient: fresh(pair.recipient) };
  const base = `/workspaces/${workspace.id}/settlements`;
  const recorded = send(
    'settlement_record', 'POST', base,
    { debt_id, amount: { amount: '1.00', currency: 'PKR' }, method: 'cash' },
    pair.payer, 201,
    { 'Idempotency-Key': `lt-${exec.vu.idInTest}-${exec.vu.iterationInScenario}-${Date.now()}` },
  );
  if (recorded && recorded.status === 'pending') {
    send('settlement_confirm', 'POST', `${base}/${recorded.id}/confirm`, null, pair.recipient, 200);
  }
  sleep(THINK * (0.5 + Math.random()));
}

// ------------------------------------------------------------------ summary

export function handleSummary(summary) {
  const value = (name, key) => summary.metrics[name]?.values[key];
  const ms = (x) => (x === undefined ? '-' : x.toFixed(0));
  const rows = [
    '| Request | Count | Rate /s | p50 ms | p95 ms | p99 ms | Unexpected | p95 target | Result |',
    '| --- | --- | --- | --- | --- | --- | --- | --- | --- |',
  ];
  for (const op of ['sign_in', ...OPS, 'refresh']) {
    const s = selector(op);
    const count = value(`lt_requests{${s}}`, 'count') || 0;
    if (!count) continue;
    const seconds = op === 'sign_in' || op === 'refresh' ? summary.state.testRunDurationMs / 1000 : DURATION;
    const errors = value(`lt_unexpected{${s}}`, 'rate') || 0;
    const p95 = value(`lt_duration{${s}}`, 'p(95)');
    const target = READS.includes(op) ? 300 : WRITES.includes(op) ? 500 : null;
    const result = target === null ? 'no target' : p95 < target && errors < 0.01 ? 'met' : 'MISSED';
    rows.push(
      `| ${op} | ${count} | ${(count / seconds).toFixed(1)} | ${ms(value(`lt_duration{${s}}`, 'p(50)'))}` +
        ` | ${ms(p95)} | ${ms(value(`lt_duration{${s}}`, 'p(99)'))} | ${(errors * 100).toFixed(2)}%` +
        ` | ${target === null ? '-' : `< ${target}`} | ${result} |`,
    );
  }
  const turnedAway = [];
  for (const op of [...OPS, 'sign_in', 'refresh']) {
    for (const status of [429, 503]) {
      const count = value(`lt_rejected{route:${op},status:${status}}`, 'count');
      if (count) turnedAway.push(`${op} ${status}: ${count}`);
    }
  }
  const dropped = value('dropped_iterations', 'count') || 0;
  return {
    stdout: [
      '',
      `users ${USERS}, expense creates ${RATE}/s, ramp ${RAMP}s, full load ${DURATION}s, think ${THINK}s`,
      `peak virtual users: ${value('vus', 'max')}; dropped expense-create iterations: ${dropped}`,
      '',
      ...rows,
      '',
      `429 and 503 by route: ${turnedAway.join(', ') || 'none'}`,
      `all unexpected responses at full load: ${((value('lt_unexpected{phase:steady}', 'rate') || 0) * 100).toFixed(2)}%`,
      '',
    ].join('\n'),
  };
}
