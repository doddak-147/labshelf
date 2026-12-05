'use client';

import { Bell, CalendarClock } from 'lucide-react';
import { FormEvent, useEffect, useRef, useState } from 'react';
import { Equipment, HOUR, Notification, WaitlistEntry, api, formatDay, formatTime, messageFor, post } from './client';
import { Modal } from './dialogs';

const statusText = {
  waiting: '대기 중', offered: '예약 제안', claimed: '예약 확정', cancelled: '신청 취소', expired: '기한 만료',
};
const noticeText: Record<Notification['kind'], string> = {
  waitlist_offer: '빈자리가 생겼어요',
  pickup_reminder: '곧 장비 인수 시간이에요',
  maintenance_hold: '점검으로 예약에 영향이 있어요',
};

export function WaitlistJoin({ item, start, close, done }: {
  item: Equipment; start: string; close: () => void; done: (entry: WaitlistEntry) => void;
}) {
  const [hours, setHours] = useState(1);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const maxHours = Math.min(4, 18 - Number(formatTime(start).slice(0, 2)));
  const end = Date.parse(start) + hours * HOUR;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError('');
    try {
      const entry = await api<WaitlistEntry>('/waitlist', post({
        equipment_id: item.id, starts_at: start, ends_at: new Date(end).toISOString(),
      }));
      done(entry);
    } catch (problem) {
      setError(messageFor(problem));
    } finally {
      setBusy(false);
    }
  }

  return <Modal title="예약 대기 신청" close={() => { if (!busy) close(); }}>
    <div className="booking-item"><span className="code">{item.code}</span><h3>{item.name}</h3></div>
    <form className="form-stack" onSubmit={submit}>
      <p className="booking-summary"><CalendarClock size={17} /> {formatDay(start)} · {formatTime(start)}–{formatTime(end)} KST</p>
      <label>이용 시간
        <select value={hours} disabled={busy} onChange={(event) => setHours(Number(event.target.value))}>
          {Array.from({ length: maxHours }, (_, index) => index + 1).map((value) =>
            <option key={value} value={value}>{value}시간</option>)}
        </select>
      </label>
      <p className="muted">선택한 시간이 비면 신청 순서대로 알림을 받습니다. 최대 10분 안에 예약을 확정할 수 있습니다.</p>
      {error && <p className="inline-error" role="alert">{error}</p>}
      <button className="button primary" disabled={busy}>{busy ? '신청 중' : '대기 신청'}</button>
    </form>
  </Modal>;
}

export function WaitlistView({ browse, claimed, target, updated }: {
  browse: () => void; claimed: (entry: WaitlistEntry, reservation: number) => void; target: number | null; updated: () => void;
}) {
  const [entries, setEntries] = useState<WaitlistEntry[] | null>(null);
  const [problem, setProblem] = useState('');
  const [pending, setPending] = useState<number | null>(null);
  const [version, setVersion] = useState(0);
  const targetRow = useRef<HTMLElement>(null);
  const hasTarget = entries?.some((entry) => entry.id === target);
  useEffect(() => {
    if (hasTarget) targetRow.current?.scrollIntoView({ block: 'nearest' });
  }, [hasTarget, target]);

  useEffect(() => {
    const controller = new AbortController();
    function refresh() {
      api<{ entries: WaitlistEntry[] }>('/waitlist', { signal: controller.signal }).then((data) => {
        setEntries(data.entries);
        setProblem('');
      }).catch((error) => {
        if (!controller.signal.aborted) setProblem(messageFor(error));
      });
    }
    refresh();
    const interval = window.setInterval(refresh, 15_000);
    return () => { controller.abort(); window.clearInterval(interval); };
  }, [version]);

  async function act(entry: WaitlistEntry, action: 'claim' | 'cancel') {
    setPending(entry.id);
    setProblem('');
    try {
      if (action === 'claim') {
        const booking = await api<{ id: number }>('/waitlist/' + entry.id + '/claim', post());
        claimed(entry, booking.id);
      } else {
        const cancelled = await api<WaitlistEntry>('/waitlist/' + entry.id + '/cancel', post());
        setEntries((current) => current?.map((row) => row.id === entry.id ? cancelled : row) ?? null);
        updated();
        setVersion((value) => value + 1);
      }
    } catch (error) {
      setProblem(messageFor(error));
    } finally {
      setPending(null);
    }
  }

  return <section className="management" aria-labelledby="waitlist-title">
    <header className="page-heading"><span className="section-kicker">학생 이용 내역</span>
      <h1 id="waitlist-title">예약 대기</h1><p>신청한 시간과 도착한 예약 제안을 확인합니다.</p>
    </header>
    <div className="list-panel">
      <div className="list-head"><h2>대기 신청 내역</h2>
        <button className="button secondary compact" onClick={() => setVersion((value) => value + 1)}>새로고침</button>
      </div>
      {problem && <p className="inline-error waitlist-error" role="alert">{problem}</p>}
      {!entries && !problem && <p className="empty-state" role="status">대기 신청을 불러오는 중입니다.</p>}
      {entries?.length === 0 && <div className="empty-state">
        <CalendarClock size={24} /><h3>대기 신청이 없습니다.</h3>
        <button className="button secondary compact" onClick={browse}>장비 찾아보기</button>
      </div>}
      {entries?.map((entry) => <article className={'reservation-row' + (entry.id === target ? ' targeted-row' : '')}
        key={entry.id} ref={entry.id === target ? targetRow : undefined} aria-label={entry.equipment + ' 대기 신청'}>
        <div><h3>{entry.equipment}</h3>
          <p>{formatDay(entry.starts_at)} · {formatTime(entry.starts_at)}–{formatTime(entry.ends_at)} KST</p>
          {entry.offer_until && <p className="pickup-reason">{formatTime(entry.offer_until)} KST까지 확정</p>}
          {entry.reservation_id && <p>예약 번호 #{entry.reservation_id}</p>}
        </div>
        <span className={'status ' + (entry.status === 'offered' ? 'warning' : entry.status === 'claimed' ? 'good' : 'neutral')}>
          <i />{statusText[entry.status]}
        </span>
        <div className="row-actions">
          {(entry.status === 'waiting' || entry.status === 'offered') &&
            <button className="button secondary compact" disabled={pending !== null} onClick={() => void act(entry, 'cancel')}>대기 취소</button>}
          {entry.status === 'offered' &&
            <button className="button primary compact" disabled={pending !== null} onClick={() => void act(entry, 'claim')}>예약 확정</button>}
        </div>
      </article>)}
    </div>
  </section>;
}

export function NotificationMenu({ go, open, setOpen }: {
  go: (item: Notification) => void; open: boolean; setOpen: (open: boolean) => void;
}) {
  const [items, setItems] = useState<Notification[]>([]);
  const [error, setError] = useState('');
  const [version, setVersion] = useState(0);
  const unread = items.filter((item) => item.read_at === null).length;

  useEffect(() => {
    const controller = new AbortController();
    function refresh() {
      api<{ notifications: Notification[] }>('/notifications', { signal: controller.signal }).then((data) => {
        setItems(data.notifications);
        setError('');
      }).catch((problem) => {
        if (!controller.signal.aborted) setError(messageFor(problem));
      });
    }
    refresh();
    const interval = window.setInterval(refresh, 15_000);
    return () => { controller.abort(); window.clearInterval(interval); };
  }, [version, open]);

  async function follow(item: Notification) {
    try {
      if (!item.read_at) {
        const result = await api<{ read_at: string }>('/notifications/' + item.id + '/read', post());
        setItems((current) => current.map((row) => row.id === item.id ? { ...row, read_at: result.read_at } : row));
        setVersion((value) => value + 1);
      }
      setOpen(false);
      go(item);
    } catch (problem) {
      setError(messageFor(problem));
    }
  }

  return <>
    <button className="button secondary compact notification-button" type="button"
      aria-label={unread ? '알림 ' + unread + '개 읽지 않음' : '알림'} onClick={() => setOpen(true)}>
      <Bell size={18} />{unread > 0 && <span>{unread}</span>}</button>
    {open && <Modal title="알림" close={() => setOpen(false)}>
      {error && <p className="inline-error" role="alert">{error}</p>}
      {!items.length && !error && <p className="muted">도착한 알림이 없습니다.</p>}
      {items.length > 0 && <ul className="notification-list">
        {items.map((item) => <li key={item.id}>
          <button type="button" onClick={() => void follow(item)}>
            <strong>{!item.read_at && <span className="notification-dot" aria-label="읽지 않음" />}{noticeText[item.kind]}</strong>
            <span>{item.equipment_name} · {formatDay(item.starts_at)} {formatTime(item.starts_at)}</span>
          </button>
        </li>)}
      </ul>}
    </Modal>}
  </>;
}
