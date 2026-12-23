import test from 'node:test';
import assert from 'node:assert/strict';
import { isLate, nextRefresh, statusLine } from '../static/refresh.js';

const SCHEDULE = { times: ['07:09', '11:09', '14:09', '16:09'], zone: 'America/Denver' };
/** A moment in Denver in winter (MST) unless another offset is given. */
const at = (day, time, offset = '-07:00') => new Date(day + 'T' + time + ':00' + offset);
const TUESDAY = '2027-01-19';

test('when a refresh is up to 20 minutes behind, expect no warning, and one after that', () => {
  const ran = at(TUESDAY, '07:10');
  assert.equal(isLate(SCHEDULE, ran, at(TUESDAY, '11:29')), null);
  assert.equal(isLate(SCHEDULE, ran, at(TUESDAY, '11:30')), '11:09 AM');
  assert.equal(isLate(SCHEDULE, at(TUESDAY, '11:09'), at(TUESDAY, '13:00')), null);
});

test('when several refreshes were missed, expect the latest one named', () => {
  assert.equal(isLate(SCHEDULE, at('2027-01-18', '16:10'), at(TUESDAY, '15:00')), '2:09 PM');
});

test('when it is outside working hours, expect no warning', () => {
  const longAgo = at('2027-01-11', '07:10');
  for (const [day, time] of [['2027-01-23', '12:00'], ['2027-01-24', '12:00'], [TUESDAY, '06:59'], [TUESDAY, '17:00']]) {
    assert.equal(isLate(SCHEDULE, longAgo, at(day, time)), null, day + ' ' + time);
  }
  assert.equal(isLate(SCHEDULE, longAgo, at(TUESDAY, '16:59')), '4:09 PM');
});

test('when it is Monday morning, expect Friday to be enough until the first refresh is due', () => {
  const friday = at('2027-01-22', '16:10');
  assert.equal(isLate(SCHEDULE, friday, at('2027-01-25', '07:29')), null);
  assert.equal(isLate(SCHEDULE, friday, at('2027-01-25', '07:30')), '7:09 AM');
});

test('when the clocks have changed, expect local times still used', () => {
  assert.equal(isLate(SCHEDULE, at('2027-03-12', '16:10'), at('2027-03-15', '07:29', '-06:00')), null);
  assert.equal(isLate(SCHEDULE, at('2027-03-12', '16:10'), at('2027-03-15', '07:30', '-06:00')), '7:09 AM');
  assert.equal(isLate(SCHEDULE, at('2027-11-05', '16:10', '-06:00'), at('2027-11-08', '07:29')), null);
  assert.equal(isLate(SCHEDULE, at('2027-11-05', '16:10', '-06:00'), at('2027-11-08', '07:30')), '7:09 AM');
});

test('when the next refresh is today or after a weekend, expect it named that way', () => {
  assert.equal(nextRefresh(SCHEDULE, at(TUESDAY, '11:08')), '11:09 AM');
  assert.equal(nextRefresh(SCHEDULE, at(TUESDAY, '11:09')), '2:09 PM');
  assert.equal(nextRefresh(SCHEDULE, at(TUESDAY, '16:09')), 'Wednesday 7:09 AM');
  assert.equal(nextRefresh(SCHEDULE, at('2027-01-22', '18:00')), 'Monday 7:09 AM');
  assert.equal(nextRefresh(SCHEDULE, at('2027-01-23', '01:00')), 'Monday 7:09 AM');
});

const NEVER = { ran: null, good: null, error: null };
const NONE = { ...NEVER, storiesLeftOut: 0, unplaced: 0, unchecked: 0, email: NEVER, meetings: { ...NEVER, empty: 0 } };
const CAPTURE = { times: ['07:19', '11:19', '14:19', '16:19'], zone: 'America/Denver' };
const line = (refresh, now = at(TUESDAY, '11:20'), demo = false, capture = {}) => (
  statusLine({
    demo, schedule: SCHEDULE, captureSchedule: CAPTURE, refresh: { ...NONE, ...refresh },
    settings: { capture: { email: false, meetings: false, ...capture } }
  }, now));
const ran = (moment) => ({ ran: moment.toISOString(), good: moment.toISOString() });

test('when all is well, expect the times and sources and nothing about zero counts', () => {
  assert.deepEqual(line(ran(at(TUESDAY, '11:10'))),
    { text: 'Updated 11:10 AM · next 2:09 PM · Jira ok · email off · meetings off', problem: '' });
});

test('when things are left out, expect each counted', () => {
  const now = ran(at(TUESDAY, '11:10'));
  assert.match(line({ ...now, storiesLeftOut: 2, unplaced: 3, unchecked: 1 }).text,
    / · Jira ok · 2 stories with no tasks of yours not shown · 3 tickets fit no goal or project · 1 card not checked · /);
  assert.match(line({ ...now, storiesLeftOut: 1, unplaced: 1, unchecked: 2 }).text,
    / · 1 story with no tasks of yours not shown · 1 ticket fits no goal or project · 2 cards not checked · /);
});

test('when Jira failed, expect the reason and the last good time', () => {
  const refresh = { ran: at(TUESDAY, '11:10').toISOString(), good: at('2027-01-18', '16:10').toISOString(), error: 'Timed out' };
  assert.deepEqual(line(refresh), {
    text: 'Updated Jan 18, 4:10 PM · next 2:09 PM · email off · meetings off', problem: 'Jira failed at 11:10 AM: Timed out'
  });
});

test('when a refresh is late, expect it said', () => {
  assert.equal(line(ran(at(TUESDAY, '07:10')), at(TUESDAY, '11:30')).problem,
    'The 11:09 AM refresh has not arrived. Refreshes need the computer on and the Claude app open.');
});

test('when nothing has ever arrived, expect that said without a warning', () => {
  assert.deepEqual(line({}, at(TUESDAY, '12:00')),
    { text: 'No refresh yet · next 2:09 PM · email off · meetings off', problem: '' });
  assert.deepEqual(line({}, at(TUESDAY, '12:00'), true), { text: 'Demo data', problem: '' });
});

// ---- email and meetings ----

const BOTH_ON = { email: true, meetings: true };
const JIRA_OK = ran(at(TUESDAY, '11:10'));
const captured = (parts, now = at(TUESDAY, '11:25'), capture = BOTH_ON) => line({ ...JIRA_OK, ...parts }, now, false, capture);

test('when both sources were read, expect how far each got', () => {
  const email = { ran: at(TUESDAY, '11:19').toISOString(), good: at('2027-01-18', '15:00').toISOString(), error: null };
  const meetings = { ...ran(at(TUESDAY, '11:20')), error: null, empty: 0 };
  assert.deepEqual(captured({ email, meetings }), {
    text: 'Updated 11:10 AM · next 2:09 PM · Jira ok · email read to Jan 18, 3:00 PM · meetings read to 11:20 AM', problem: ''
  });
});

test('when a source is on but was never read, expect that said without a warning', () => {
  const { text, problem } = captured({}, at(TUESDAY, '11:28'));
  assert.match(text, / · email not read yet · meetings not read yet$/);
  assert.equal(problem, '');
});

test('when meetings had nothing to read, expect them counted', () => {
  const meetings = { ...ran(at(TUESDAY, '11:20')), error: null };
  assert.match(captured({ meetings: { ...meetings, empty: 2 } }).text, / · 2 recent meetings had nothing to read$/);
  assert.match(captured({ meetings: { ...meetings, empty: 1 } }).text, / · 1 recent meeting had nothing to read$/);
  assert.doesNotMatch(captured({ meetings: { ...meetings, empty: 2 } }, undefined, { email: true }).text, /nothing to read/);
});

test('when sources fail, expect each on its own line and a source that is off left out', () => {
  const failed = { ran: at(TUESDAY, '11:19').toISOString(), good: null, error: 'Timed out' };
  const jira = { ran: at(TUESDAY, '11:10').toISOString(), good: null, error: 'No answer' };
  const parts = { ...jira, email: failed, meetings: { ...failed, empty: 0 } };
  assert.equal(captured(parts).problem, 'Jira failed at 11:10 AM: No answer\n'
    + 'Email failed at 11:19 AM: Timed out\nMeetings failed at 11:19 AM: Timed out');
  assert.equal(captured(parts, undefined, { meetings: true }).problem,
    'Jira failed at 11:10 AM: No answer\nMeetings failed at 11:19 AM: Timed out');
});

test('when the email and meetings read is late, expect it said once, and only while a source is on', () => {
  const old = { ...ran(at(TUESDAY, '07:20')), error: 'Timed out' };
  const parts = { email: old, meetings: { ...old, empty: 0 } };
  const late = 'The 11:19 AM email and meetings read has not arrived.';
  assert.equal(captured(parts, at(TUESDAY, '11:40')).problem, late);
  assert.doesNotMatch(captured(parts, at(TUESDAY, '11:39')).problem, /has not arrived/);
  assert.equal(captured(parts, at(TUESDAY, '11:40'), {}).problem, '');
});

test('when only one source was in the newest run, expect no warning that the run is missing', () => {
  const email = { ...ran(at(TUESDAY, '07:20')), error: null };
  const meetings = { ...ran(at(TUESDAY, '11:20')), error: null, empty: 0 };
  assert.equal(captured({ email, meetings }, at(TUESDAY, '11:40')).problem, '');
});
