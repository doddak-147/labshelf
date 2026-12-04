'use client';

import { CalendarDays, Clock3, MapPin, X } from 'lucide-react';
import { FormEvent, ReactNode, useEffect, useRef, useState } from 'react';
import {
  ApiError, Equipment, HOUR, Reservation, Session, User, Role, api, categories, formatDay, formatTime,
  messageFor, parseAccessories, post,
} from './client';

export function Modal({ title, children, close, wide = false }: {
  title: string; children: ReactNode; close: () => void; wide?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => { ref.current?.showModal(); }, []);
  return (
    <dialog ref={ref} aria-labelledby="dialog-title" className={wide ? 'dialog dialog-wide' : 'dialog'} onCancel={(event) => {
      event.preventDefault();
      close();
    }}>
      <div className="dialog-head">
        <h2 id="dialog-title">{title}</h2>
        <button type="button" className="icon-button" aria-label="닫기" onClick={close}><X size={20} /></button>
      </div>
      {children}
    </dialog>
  );
}

export function SignIn({ allowDemo, close, onSuccess }: {
  allowDemo: boolean; close: () => void; onSuccess: (user: User) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function signIn(path: string, body: object) {
    setBusy(true);
    setError('');
    try {
      const { user } = await api<{ user: User }>(path, post(body));
      onSuccess(user);
    } catch (problem) {
      setError(messageFor(problem));
    } finally {
      setBusy(false);
    }
  }
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    void signIn('/session', { email: data.get('email'), password: data.get('password') });
  }
  return (
    <Modal title="로그인" close={() => { if (!busy) close(); }}>
      {allowDemo && <div className="demo-login">
        <p>실습 장비 대여를 체험할 계정을 선택하세요.</p>
        <div className="demo-options">
          {([['student', '학생으로 체험'], ['manager', '관리자로 체험']] as const).map(([role, label]) => (
            <button key={role} className="button secondary" disabled={busy} onClick={() => void signIn('/session/demo', { role: role as Role })}>{label}</button>
          ))}
        </div>
      </div>}
      <form className="form-stack" onSubmit={submit}>
        <label>이메일<input name="email" type="email" autoComplete="username" required maxLength={254} /></label>
        <label>비밀번호<input name="password" type="password" autoComplete="current-password" required maxLength={256} /></label>
        {error && <p className="inline-error" role="alert">{error}</p>}
        <button className="button primary" disabled={busy}>로그인</button>
      </form>
    </Modal>
  );
}

export function BookingDialog({ equipment, initialDate, initialStart, dates, reservation, close, onBooked }: {
  equipment: Pick<Equipment, 'id' | 'name' | 'code' | 'location'>;
  initialDate: string; initialStart?: string; dates: Session['window']; reservation?: Reservation;
  close: () => void; onBooked: (day: string) => void;
}) {
  const [day, setDay] = useState(initialDate);
  const [starts, setStarts] = useState<string[]>([]);
  const [start, setStart] = useState(initialStart ?? '');
  const initialDuration = reservation ? (Date.parse(reservation.ends_at) - Date.parse(reservation.starts_at)) / HOUR : 1;
  const [duration, setDuration] = useState(initialDuration);
  const [loadedDay, setLoadedDay] = useState('');
  const [version, setVersion] = useState(0);
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);
  const [uncertain, setUncertain] = useState(false);
  const requestKey = useRef<string | null>(null);
  const resource = reservation ? '/reservations/' + reservation.id : '/equipment/' + equipment.id;
  useEffect(() => {
    const controller = new AbortController();
    api<{ starts: string[] }>(resource + '/availability?day=' + day, {
      signal: controller.signal,
    }).then((data) => {
      setStarts(data.starts);
      setLoadedDay(day);
      setStart((current) => data.starts.find((value) => Date.parse(value) === Date.parse(current)) ?? '');
    }).catch((problem) => {
      if (controller.signal.aborted) return;
      setError(messageFor(problem));
      setStarts([]);
      setLoadedDay(day);
    });
    return () => controller.abort();
  }, [day, resource, version]);

  const startAt = start ? Date.parse(start) : 0;
  const freeTimes = new Set(starts.map((time) => Date.parse(time)));
  const durations = [1, 2, 3, 4].filter((hours) => start && Array.from(
    { length: hours }, (_, index) => startAt + index * HOUR,
  ).every((time) => freeTimes.has(time)));
  const selectedHours = durations.includes(duration) ? duration : 1;
  const unchanged = reservation && startAt === Date.parse(reservation.starts_at) && selectedHours === initialDuration;
  const loading = loadedDay !== day;
  const frozen = pending || uncertain;
  async function reserve(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending || loading || !durations.length || unchanged) return;
    setPending(true);
    setError('');
    const times = { starts_at: start, ends_at: new Date(startAt + selectedHours * HOUR).toISOString() };
    try {
      if (reservation) {
        const result = await api<{ id: number }>('/reservations/' + reservation.id + '/schedule', {
          ...post(times), method: 'PATCH',
        });
        if (result?.id !== reservation.id) throw new ApiError('예약 변경 결과를 다시 확인해 주세요.');
      } else {
        requestKey.current ??= crypto.randomUUID();
        const result = await api<{ id: number }>('/reservations', {
          ...post({ equipment_id: equipment.id, ...times }),
          headers: { 'Idempotency-Key': requestKey.current },
        });
        if (!Number.isInteger(result?.id)) throw new ApiError('예약 결과를 다시 확인해 주세요.');
      }
      onBooked(day);
    } catch (problem) {
      const ambiguous = problem instanceof ApiError && (problem.status === undefined || problem.status >= 500);
      setUncertain(ambiguous);
      setError(ambiguous ? '응답을 받지 못했습니다. 선택한 시간의 처리 결과를 다시 확인해 주세요.' : messageFor(problem));
      if (!ambiguous) requestKey.current = null;
      if (problem instanceof ApiError && ['slot_conflict', 'equipment_unavailable', 'booking_window', 'awaiting_return', 'waitlist_hold'].includes(problem.code ?? '')) {
        setStart('');
        setVersion((count) => count + 1);
        setLoadedDay('');
      }
    } finally {
      setPending(false);
    }
  }
  return (
    <Modal title={reservation ? '예약 시간 변경' : '장비 예약'} close={() => { if (!pending) close(); }}>
      <div className="booking-item">
        <span className="code">{equipment.code}</span>
        <h3>{equipment.name}</h3>
        <span><MapPin size={15} /> {equipment.location}</span>
      </div>
      <form className="form-stack" onSubmit={reserve}>
        {reservation && <p className="muted">기존 시간 {formatDay(reservation.starts_at)} · {formatTime(reservation.starts_at)}–{formatTime(reservation.ends_at)}</p>}
        <label>이용 날짜
          <input type="date" value={day} min={dates.today} max={dates.last_date} required disabled={frozen} onChange={(event) => {
            if (!event.target.value) return;
            setDay(event.target.value);
            setStart('');
            setDuration(1);
            setError('');
          }} />
        </label>
        <fieldset className="slot-fieldset">
          <legend>시작 시간 <span>KST</span></legend>
          {loading && <p className="muted" role="status">예약 가능 시간을 불러오는 중입니다.</p>}
          {!loading && starts.length === 0 && !error && <p className="muted">선택한 날짜에 예약 가능한 시간이 없습니다.</p>}
          {!loading && <div className="slot-grid">{starts.map((time) => (
            <button type="button" key={time} aria-pressed={start === time} className="slot" disabled={frozen} onClick={() => {
              setStart(time);
              setDuration(1);
              setError('');
            }}>{formatTime(time)}</button>
          ))}</div>}
        </fieldset>
        {start && <label>이용 시간
          <select value={selectedHours} disabled={frozen} onChange={(event) => setDuration(Number(event.target.value))}>
            {durations.map((hours) => <option value={hours} key={hours}>{hours}시간</option>)}
          </select>
        </label>}
        {start && <>
          <p className="booking-summary"><CalendarDays size={17} /> {formatDay(day)} <Clock3 size={17} /> {formatTime(start)}–{formatTime(startAt + selectedHours * HOUR)}</p>
          <p className="muted">시작 시각부터 20분 이내에 장비를 인수하세요.</p>
        </>}
        {error && <p className="inline-error" role="alert">{error}</p>}
        <button className="button primary" disabled={pending || loading || !durations.length || unchanged}>
          {pending ? '예약을 확인하는 중' : uncertain ? '예약 결과 다시 확인' : reservation ? '변경 확정' : '예약 확정'}
        </button>
      </form>
    </Modal>
  );
}

export function RegisterDialog({ close, onRegistered }: { close: () => void; onRegistered: () => void }) {
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError('');
    try {
      await api('/equipment', post({
        ...Object.fromEntries(form), accessories: parseAccessories(String(form.get('accessories'))),
      }));
      onRegistered();
    } catch (problem) {
      setError(messageFor(problem));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal title="장비 등록" close={() => { if (!busy) close(); }}>
      <form className="form-stack" onSubmit={submit}>
        <label>장비 코드<input name="code" required pattern={"[A-Z][A-Z0-9\\-]{2,19}"} maxLength={20} placeholder="NB-002" /></label>
        <label>장비 이름<input name="name" required minLength={2} maxLength={60} /></label>
        <label>분류<select name="category">{Object.entries(categories).map(([key, label]) => <option value={key} key={key}>{label}</option>)}</select></label>
        <label>구성과 사양<input name="detail" required minLength={2} maxLength={150} /></label>
        <label>장비 인수 장소<input name="location" required minLength={2} maxLength={80} /></label>
        <label>구성품 (선택)<input name="accessories" placeholder="충전기, 보관 케이스" maxLength={600} /></label>
        <label>장비 상태<select name="state"><option value="ready">예약 가능</option><option value="maintenance">점검 중</option></select></label>
        {error && <p className="inline-error" role="alert">{error}</p>}
        <button className="button primary" disabled={busy}>{busy ? '등록 중' : '장비 등록'}</button>
      </form>
    </Modal>
  );
}
