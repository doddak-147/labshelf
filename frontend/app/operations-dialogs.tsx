'use client';

import { CalendarDays, ChevronLeft, ChevronRight, Wrench } from 'lucide-react';
import { FormEvent, useEffect, useState } from 'react';
import {
  CalendarDay, Equipment, HOUR, MaintenanceWindow, Session, SlotStatus, addDays, api, dateKey,
  formatDay, formatTime, messageFor, post,
} from './client';
import { Modal } from './dialogs';

const slotLabels: Record<SlotStatus, string> = {
  available: '예약 가능', reserved: '예약됨', waitlist_hold: '대기 제안 중',
  maintenance: '점검 중', awaiting_return: '반납 대기', closed: '지난 시간',
};

export function CalendarDialog({ equipment, initialDay, dates, close, choose, waitlist }: {
  equipment: Equipment; initialDay: string; dates: Session['window']; close: () => void;
  choose: (item: Equipment, day: string, start: string) => void;
  waitlist: (item: Equipment, day: string, start: string) => void;
}) {
  const [day, setDay] = useState(initialDay);
  const [week, setWeek] = useState<{ day: string; days: CalendarDay[] } | null>(null);
  const [selectedDay, setSelectedDay] = useState(initialDay);
  const [error, setError] = useState('');
  const [reload, setReload] = useState(0);
  const current = week?.day === day ? week.days : null;
  const daily = current?.find((entry) => entry.date === selectedDay) ?? current?.[0];
  useEffect(() => {
    const controller = new AbortController();
    api<{ days: CalendarDay[] }>('/equipment/' + equipment.id + '/calendar?day=' + day, {
      signal: controller.signal,
    }).then((data) => {
      setWeek({ day, days: data.days });
      setError('');
    }).catch((problem) => {
      if (!controller.signal.aborted) setError(messageFor(problem));
    });
    return () => controller.abort();
  }, [day, equipment.id, reload]);

  function shift(delta: number) {
    setError('');
    setDay((previous) => {
      const candidate = addDays(previous, delta);
      return candidate < dates.today ? dates.today : candidate > dates.last_date ? dates.last_date : candidate;
    });
  }

  function slotAction(date: string, slot: CalendarDay['slots'][number]) {
    const label = slotLabels[slot.status];
    const css = 'calendar-cell calendar-' + slot.status;
    const timeLabel = formatDay(date) + ' ' + formatTime(slot.starts_at);
    if (slot.status === 'available') {
      return <button type="button" className={css} aria-label={timeLabel + ' 예약 가능'}
        onClick={() => choose(equipment, date, slot.starts_at)}>{label}</button>;
    }
    if ((slot.status === 'reserved' || slot.status === 'waitlist_hold') && Date.parse(slot.starts_at) > Date.now()) {
      return <button type="button" className={css} aria-label={timeLabel + ' ' + label + ' · 대기 신청'}
        onClick={() => waitlist(equipment, date, slot.starts_at)}>{label}</button>;
    }
    return <span className={css}>{label}</span>;
  }

  return <Modal title="장비 주간 일정" close={close} wide>
    <div className="calendar-head">
      <div><span className="code">{equipment.code}</span><h3>{equipment.name}</h3></div>
      <div className="calendar-controls">
        <button className="icon-button" type="button" aria-label="이전 7일" disabled={day <= dates.today} onClick={() => shift(-7)}><ChevronLeft size={18} /></button>
        <span>{formatDay(day)}{current && current.length > 1 && <> – {formatDay(current.at(-1)!.date)}</>}</span>
        <button className="icon-button" type="button" aria-label="다음 7일" disabled={addDays(day, 7) > dates.last_date} onClick={() => shift(7)}><ChevronRight size={18} /></button>
      </div>
    </div>
    <div className="calendar-legend" aria-label="일정 상태">
      {Object.entries(slotLabels).map(([key, label]) => <span className={'calendar-key calendar-' + key} key={key}>{label}</span>)}
    </div>
    <p className="muted tool-description">예약된 시간이나 대기 제안 중인 시간을 눌러 대기 신청할 수 있습니다.</p>
    {error && <div className="inline-error" role="alert">{error} <button className="button secondary compact" onClick={() => { setError(''); setReload((count) => count + 1); }}>다시 불러오기</button></div>}
    {!error && !current && <p role="status" className="muted">주간 일정을 불러오는 중입니다.</p>}
    {!error && current && daily && <div className="calendar-day-view">
      <label>날짜
        <select aria-label="조회할 날짜" value={daily.date} onChange={(event) => setSelectedDay(event.target.value)}>
          {current.map((entry) => <option key={entry.date} value={entry.date}>{formatDay(entry.date)}</option>)}
        </select>
      </label>
      <ul aria-label="선택한 날짜의 장비 일정">
        {daily.slots.map((slot) => <li key={slot.starts_at}>
          <time dateTime={slot.starts_at}>{formatTime(slot.starts_at)}</time>
          {slotAction(daily.date, slot)}
        </li>)}
      </ul>
    </div>}
    {!error && current && <div className="calendar-scroll" role="region" aria-label="요일과 시간별 장비 일정" tabIndex={0}>
      <table className="calendar-table">
        <thead><tr><th scope="col">시각</th>{current.map((entry) => <th key={entry.date} scope="col">{formatDay(entry.date)}</th>)}</tr></thead>
        <tbody>{current[0].slots.map((slot, index) => <tr key={slot.starts_at}>
          <th scope="row">{formatTime(slot.starts_at)}</th>
          {current.map((entry) => <td key={entry.date}>{slotAction(entry.date, entry.slots[index])}</td>)}
        </tr>)}</tbody>
      </table>
    </div>}
  </Modal>;
}

export function ReplacementDialog({ reservation, close, done }: {
  reservation: { id: number; equipment: string }; close: () => void; done: (message: string) => void;
}) {
  const [items, setItems] = useState<Equipment[] | null>(null);
  const [selected, setSelected] = useState('');
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    api<{ equipment: Equipment[] }>('/reservations/' + reservation.id + '/alternatives', { signal: controller.signal })
      .then((data) => setItems(data.equipment))
      .catch((problem) => { if (!controller.signal.aborted) setError(messageFor(problem)); });
    return () => controller.abort();
  }, [reservation.id, revision]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const choice = items?.find((item) => String(item.id) === selected);
    if (!choice) return;
    setPending(true);
    setError('');
    try {
      await api('/reservations/' + reservation.id + '/equipment', {
        method: 'PATCH', body: JSON.stringify({ equipment_id: choice.id }),
      });
      done(choice.name + '으로 변경했습니다.');
    } catch (problem) {
      setError(messageFor(problem));
      setSelected('');
      setRevision((count) => count + 1);
    } finally {
      setPending(false);
    }
  }

  return <Modal title="대체 장비 배정" close={() => { if (!pending) close(); }}>
    <p className="muted tool-description">기존 장비는 {reservation.equipment}입니다. 예약 시간은 유지됩니다.</p>
    <form className="form-stack" onSubmit={submit}>
      {!items && !error && <p role="status" className="muted">예약 시간에 가능한 장비를 찾는 중입니다.</p>}
      {items?.length === 0 && <p className="muted">같은 분류에서 이용 가능한 장비를 찾지 못했습니다.</p>}
      {items && items.length > 0 && <label>대체 장비
        <select required value={selected} onChange={(event) => setSelected(event.target.value)}>
          <option value="">장비를 선택하세요</option>
          {items.map((item) => <option value={item.id} key={item.id}>{item.name} · {item.code}</option>)}
        </select>
      </label>}
      {error && <p role="alert" className="inline-error">{error}</p>}
      <button className="button primary" disabled={!selected || pending}>{pending ? '변경 중' : '배정 확정'}</button>
    </form>
  </Modal>;
}

export function MaintenanceDialog({ item, close, updated, replace }: {
  item: Equipment; close: () => void; updated: (message: string) => void;
  replace: (reservation: { id: number; equipment: string }) => void;
}) {
  const [windows, setWindows] = useState<MaintenanceWindow[] | null>(null);
  const [revision, setRevision] = useState(0);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    api<{ windows: MaintenanceWindow[] }>('/equipment/' + item.id + '/maintenance', { signal: controller.signal })
      .then((data) => setWindows(data.windows))
      .catch((problem) => { if (!controller.signal.aborted) setError(messageFor(problem)); });
    return () => controller.abort();
  }, [item.id, revision]);

  async function save(path: string, data: object | undefined, message: string) {
    setPending(true);
    setError('');
    try {
      const response = await api<{ affected?: MaintenanceWindow['affected'] }>(path, post(data));
      const affectedCount = response.affected?.length;
      updated(affectedCount ? message + ' 기존 예약 ' + affectedCount + '건을 확인하세요.' : message);
      setRevision((count) => count + 1);
      return true;
    } catch (problem) {
      setError(messageFor(problem));
      return false;
    } finally {
      setPending(false);
    }
  }
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    const succeeded = await save('/equipment/' + item.id + '/maintenance', {
      reason: data.get('reason'),
      starts_at: String(data.get('starts_at')) + ':00+09:00',
      ends_at: String(data.get('ends_at')) + ':00+09:00',
    }, '점검 일정을 등록했습니다.');
    if (succeeded) form.reset();
  }
  const initial = new Date(Date.now() + 30 * 60_000);
  const finish = new Date(initial.getTime() + HOUR);
  const localValue = (value: Date) => dateKey(value.toISOString()) + 'T' + formatTime(value.toISOString());
  return <Modal title="장비 점검 일정" close={() => { if (!pending) close(); }} wide>
    <div className="calendar-head">
      <div><span className="code">{item.code}</span><h3>{item.name}</h3></div>
    </div>
    <div className="maintenance-layout">
      <section className="maintenance-schedule" aria-label="등록된 점검">
        {!windows && !error && <p className="muted" role="status">점검 일정을 불러오는 중입니다.</p>}
        {windows?.length === 0 && <p className="muted">등록된 점검 일정이 없습니다.</p>}
        {windows?.map((entry) => <article className="maintenance-entry" key={entry.id}>
          <div className="maintenance-title"><strong><Wrench size={15} />{entry.reason}</strong>
            <span className={'status ' + (entry.finished || entry.cancelled_at ? 'neutral' : 'warning')}>{entry.cancelled_at ? '취소됨' : entry.finished ? '종료' : '점검 예정·진행'}</span></div>
          <p>{formatDay(entry.starts_at)} {formatTime(entry.starts_at)} – {formatDay(entry.ends_at)} {formatTime(entry.ends_at)}</p>
          {entry.affected.length > 0 && <ul className="affected-list" aria-label="영향받는 예약">
            {entry.affected.map((booking) => <li key={booking.id}>
              <span>{booking.borrower} · {formatDay(booking.starts_at)} {formatTime(booking.starts_at)}</span>
              {booking.status === 'reserved' ? <button className="button compact secondary" type="button" onClick={() => replace({ id: booking.id, equipment: item.name })}>대체 장비 배정</button>
                : <span className="status warning">반납 확인 필요</span>}
            </li>)}
          </ul>}
          {!entry.cancelled_at && !entry.finished && <button type="button" className="button secondary compact" disabled={pending}
            onClick={() => void save('/equipment/' + item.id + '/maintenance/' + entry.id + '/cancel', undefined, '점검 일정을 취소했습니다.')}>점검 취소</button>}
        </article>)}
      </section>
      <form className="form-stack maintenance-form" onSubmit={submit}>
        <h3><CalendarDays size={17} /> 점검 등록</h3>
        <label>점검 사유<input name="reason" minLength={2} maxLength={120} required placeholder="예: 렌즈 점검" /></label>
        <label>시작 시각 (KST)<input name="starts_at" type="datetime-local" defaultValue={localValue(initial)} required /></label>
        <label>종료 시각 (KST)<input name="ends_at" type="datetime-local" defaultValue={localValue(finish)} required /></label>
        <button className="button primary" disabled={pending}>{pending ? '처리 중' : '점검 일정 등록'}</button>
      </form>
    </div>
    {error && <p className="inline-error" role="alert">{error}</p>}
  </Modal>;
}
