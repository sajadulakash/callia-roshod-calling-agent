// Display helpers: Bangladesh time, taka, durations and plain-word labels.

const TZ = 'Asia/Dhaka';

export function formatMoney(value) {
  if (value === null || value === undefined || value === '') return '—';
  const n = Number(value);
  if (Number.isNaN(n)) return '—';
  const opts = Number.isInteger(n) ? { maximumFractionDigits: 0 } : { minimumFractionDigits: 2, maximumFractionDigits: 2 };
  const s = Math.abs(n).toLocaleString('en-US', opts);
  return `${n < 0 ? '-' : ''}৳${s}`;
}

export function formatNumber(value) {
  if (value === null || value === undefined) return '—';
  return Number(value).toLocaleString('en-US');
}

export function formatDateTime(iso) {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  return d.toLocaleString('en-GB', {
    timeZone: TZ,
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
    hour12: true,
  });
}

export function formatTime(iso) {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  return d.toLocaleTimeString('en-GB', { timeZone: TZ, hour: 'numeric', minute: '2-digit', hour12: true });
}

// Plain date (YYYY-MM-DD from the server) shown as "5 Jan 2027". No time-zone shift.
export function formatDate(value) {
  if (!value) return '—';
  const [y, m, d] = String(value).slice(0, 10).split('-').map(Number);
  if (!y || !m || !d) return String(value);
  const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  return `${d} ${months[m - 1]} ${y}`;
}

export function formatDuration(secs) {
  if (secs === null || secs === undefined) return '—';
  const s = Math.max(0, Math.round(Number(secs)));
  const m = Math.floor(s / 60);
  const r = s % 60;
  return m ? `${m}m ${String(r).padStart(2, '0')}s` : `${r}s`;
}

// Today's date in Bangladesh as YYYY-MM-DD.
export function todayDhaka(offsetDays = 0) {
  const d = new Date(Date.now() + offsetDays * 86400000);
  const parts = new Intl.DateTimeFormat('en-CA', { timeZone: TZ, year: 'numeric', month: '2-digit', day: '2-digit' }).format(d);
  return parts; // en-CA gives YYYY-MM-DD
}

// For <input type="datetime-local">: ISO (UTC) -> "YYYY-MM-DDTHH:mm" in Dhaka time.
export function isoToDhakaInput(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  const p = Object.fromEntries(
    new Intl.DateTimeFormat('en-GB', {
      timeZone: TZ, year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false,
    }).formatToParts(d).map((x) => [x.type, x.value]),
  );
  const hour = p.hour === '24' ? '00' : p.hour;
  return `${p.year}-${p.month}-${p.day}T${hour}:${p.minute}`;
}

// "YYYY-MM-DDTHH:mm" typed as Dhaka time -> ISO in UTC. Bangladesh is UTC+6 all year (no DST).
export function dhakaInputToIso(value) {
  if (!value) return null;
  return new Date(`${value}:00+06:00`).toISOString();
}

export const STATUS_LABELS = {
  queued: 'Queued',
  ringing: 'Ringing',
  in_progress: 'In progress',
  completed: 'Completed',
  no_answer: 'No answer',
  declined: 'Declined',
  callback_scheduled: 'Callback scheduled',
  scheduled: 'Callback scheduled',
  cancelled: 'Cancelled',
  ended_by_staff: 'Ended by staff',
  failed: 'Failed',
  done: 'Done',
};

export const STATUS_TONES = {
  queued: 'neutral',
  ringing: 'info',
  in_progress: 'live',
  completed: 'good',
  no_answer: 'warn',
  declined: 'warn',
  callback_scheduled: 'info',
  scheduled: 'info',
  cancelled: 'neutral',
  ended_by_staff: 'neutral',
  failed: 'bad',
  done: 'good',
};

export const OUTCOME_LABELS = {
  interested: 'Interested',
  not_interested: 'Not interested',
  callback_requested: 'Asked for a callback',
  busy: 'Busy',
  do_not_call: 'Do not call',
  wrong_person: 'Wrong person',
  rude_ended: 'Ended: rude',
  off_topic_ended: 'Ended: joking',
  dropped: 'Call dropped',
};

export const OUTCOME_TONES = {
  interested: 'good',
  not_interested: 'neutral',
  callback_requested: 'info',
  busy: 'neutral',
  do_not_call: 'bad',
  wrong_person: 'warn',
  rude_ended: 'bad',
  off_topic_ended: 'warn',
  dropped: 'warn',
};

export const SOURCE_LABELS = {
  auto: 'Automatic',
  callback: 'Callback',
  call_now: 'Call now',
};

export const PITCH_LABELS = {
  NEVER_SPENT: 'Never spent',
  CAMPAIGN_GAP: 'Campaign gap',
  CREDIT_REMINDER: 'Credit reminder',
};

export const REASON_TEXT = {
  NO_CREDIT: 'No credit left, so Callia will not call.',
  DO_NOT_CALL: 'This employee asked not to be called.',
  CALLING_OFF: 'Calling is switched off for this employee.',
  BAD_NUMBER: 'The phone number is not a valid Bangladeshi mobile number.',
  OUTSIDE_HOURS: 'Outside calling hours.',
  MASTER_OFF: 'Calling is paused for everyone (master switch is off).',
  ALREADY_ACTIVE: 'This employee already has a call waiting or in progress.',
  CREDIT_RULE: 'Skipped by the credit rules (too little credit left, or most of it already spent).',
  CALLED_RECENTLY: 'Called recently. Waiting for the minimum gap between calls.',
  RETRY_LIMIT: 'No more retries after unanswered calls.',
  DATA_UNAVAILABLE: 'Roshod data is not available right now.',
};

export function reasonText(code, fallback) {
  return fallback || REASON_TEXT[code] || code || '';
}

export const CAMPAIGN_RESULT_LABELS = {
  QUALIFIED: 'Already qualifies',
  REACHABLE: 'Can still qualify',
  OUT_OF_REACH: 'Out of reach',
};

export const WEEKDAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];

// "09:00" -> "9:00 AM"
export function formatClock(hhmm) {
  if (!hhmm) return '—';
  const [h, m] = hhmm.split(':').map(Number);
  const suffix = h >= 12 ? 'PM' : 'AM';
  const h12 = h % 12 === 0 ? 12 : h % 12;
  return `${h12}:${String(m).padStart(2, '0')} ${suffix}`;
}

export const BUYER_TYPE_LABELS = {
  regular: 'Regular buyer',
  infrequent: 'Infrequent buyer',
  never: 'Never bought',
};

export const RATING_LABELS = { good: 'Good', needs_fix: 'Needs fixing', bad: 'Bad' };
export const RATING_TONES = { good: 'good', needs_fix: 'warn', bad: 'bad' };
export const REVIEW_TAG_LABELS = {
  rude: 'Rude',
  repeated: 'Repeated itself',
  wrong_price: 'Wrong price',
  misunderstood: 'Misunderstood',
  no_campaign: 'No campaign',
  too_long: 'Too long',
  too_fast: 'Too fast',
  other: 'Other',
};
