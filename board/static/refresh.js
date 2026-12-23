// What the page says about refreshes, worked out without the DOM. Times are the refresh schedule's own zone,
// whatever the Mac is set to.

const GRACE_MINUTES = 20;
const WORK_START = 7 * 60;
const WORK_END = 17 * 60;
const DAY_MS = 24 * 60 * 60 * 1000;
const WEEKEND = ['Saturday', 'Sunday'];

/** The calendar day and the minutes past midnight at a moment, in a time zone. */
function wallClock(moment, zone) {
  const parts = Object.fromEntries(new Intl.DateTimeFormat('en-US', {
    timeZone: zone, hourCycle: 'h23', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit'
  }).formatToParts(moment).map(({ type, value }) => [type, value]));
  return { day: parts.year + '-' + parts.month + '-' + parts.day, minutes: Number(parts.hour) * 60 + Number(parts.minute) };
}

const inUtc = (day, options) => new Date(day + 'T00:00:00Z').toLocaleDateString('en-US', { timeZone: 'UTC', ...options });
const weekday = (day) => inUtc(day, { weekday: 'long' });
const dayAfter = (day) => new Date(Date.parse(day + 'T00:00:00Z') + DAY_MS).toISOString().slice(0, 10);

function clock(minutes) {
  const hour = Math.floor(minutes / 60);
  return (hour % 12 || 12) + ':' + String(minutes % 60).padStart(2, '0') + (hour < 12 ? ' AM' : ' PM');
}

const slots = (schedule) => schedule.times
  .map((time) => Number(time.slice(0, 2)) * 60 + Number(time.slice(3))).sort((a, b) => a - b);

/** When the next refresh is due, in words. */
export function nextRefresh(schedule, now) {
  const today = wallClock(now, schedule.zone);
  const later = slots(schedule).find((slot) => slot > today.minutes);
  if (later !== undefined && !WEEKEND.includes(weekday(today.day))) return clock(later);
  let day = dayAfter(today.day);
  while (WEEKEND.includes(weekday(day))) day = dayAfter(day);
  return weekday(day) + ' ' + clock(slots(schedule)[0]);
}

/** The refresh that should have arrived by now but hasn't, in words, or null. */
export function isLate(schedule, ran, now) {
  const today = wallClock(now, schedule.zone);
  if (WEEKEND.includes(weekday(today.day)) || today.minutes < WORK_START || today.minutes >= WORK_END) return null;
  const due = slots(schedule).findLast((slot) => slot + GRACE_MINUTES < today.minutes);
  if (due === undefined) return null;
  const last = wallClock(ran, schedule.zone);
  const arrived = last.day > today.day || (last.day === today.day && last.minutes >= due);
  return arrived ? null : clock(due);
}

function timeText(iso, schedule, now) {
  const then = wallClock(new Date(iso), schedule.zone);
  const isToday = then.day === wallClock(now, schedule.zone).day;
  return (isToday ? '' : inUtc(then.day, { month: 'short', day: 'numeric' }) + ', ') + clock(then.minutes);
}

function counted(count, one, many) {
  return count ? [count + ' ' + (count === 1 ? one : many)] : [];
}

const isOn = ({ settings, refresh }, source) => settings.capture[source] && refresh[source].ran;

function jiraProblem({ schedule, refresh }, now) {
  if (!refresh.ran) return [];
  const missed = isLate(schedule, new Date(refresh.ran), now);
  if (missed) {
    return ['The ' + missed + ' refresh has not arrived. Refreshes need the computer on and the Claude app open.'];
  }
  return refresh.error ? ['Jira failed at ' + timeText(refresh.ran, schedule, now) + ': ' + refresh.error] : [];
}

function captureProblems(board, now) {
  const { captureSchedule: schedule, refresh } = board;
  const read = [['email', 'Email'], ['meetings', 'Meetings']].filter(([source]) => isOn(board, source));
  if (!read.length) return [];
  // One run reads both, so the newest time says when a run last arrived.
  const missed = isLate(schedule, new Date(Math.max(...read.map(([source]) => Date.parse(refresh[source].ran)))), now);
  if (missed) return ['The ' + missed + ' email and meetings read has not arrived.'];
  return read.filter(([source]) => refresh[source].error).map(([source, name]) => (
    name + ' failed at ' + timeText(refresh[source].ran, schedule, now) + ': ' + refresh[source].error));
}

function captureText({ captureSchedule: schedule, refresh, settings }, now) {
  const { email, meetings } = settings.capture;
  const read = (source, words) => (refresh[source].good
    ? words + timeText(refresh[source].good, schedule, now) : source + ' not read yet');
  return [
    email ? read('email', 'email read to ') : 'email off',
    meetings ? read('meetings', 'meetings read to ') : 'meetings off',
    ...(meetings ? counted(refresh.meetings.empty, 'recent meeting had nothing to read', 'recent meetings had nothing to read') : [])
  ];
}

/** What the top of the page says: a quiet line, and any problems, one to a line. */
export function statusLine(board, now) {
  const { schedule, refresh, demo } = board;
  if (demo && !refresh.ran) return { text: 'Demo data', problem: captureProblems(board, now).join('\n') };
  const text = [
    ...(demo ? ['Demo data'] : []),
    refresh.good ? 'Updated ' + timeText(refresh.good, schedule, now) : 'No refresh yet',
    'next ' + nextRefresh(schedule, now),
    ...(refresh.good && !refresh.error ? ['Jira ok'] : []),
    ...counted(refresh.storiesLeftOut, 'story with no tasks of yours not shown', 'stories with no tasks of yours not shown'),
    ...counted(refresh.unplaced, 'ticket fits no goal or project', 'tickets fit no goal or project'),
    ...counted(refresh.unchecked, 'card not checked', 'cards not checked'),
    ...captureText(board, now)
  ].join(' · ');
  return { text, problem: [...jiraProblem(board, now), ...captureProblems(board, now)].join('\n') };
}
