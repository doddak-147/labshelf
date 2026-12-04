'use client';

import { CalendarCheck, CircleAlert, Clock3, History, PackageCheck, Plus } from 'lucide-react';
import { useEffect, useState } from 'react';
import { Action, Equipment, Reservation, ReservationEvent, User, actionLabels, api, categories, formatDay, formatTime, messageFor, post, statusLabels } from './client';
import { Modal, RegisterDialog } from './dialogs';

type Filter = 'all' | 'reserved' | 'checked_out' | 'overdue' | 'closed';

function badge(row: Reservation) {
  if (row.overdue) return { text: '연체', color: 'danger' };
  if (row.expired) return { text: '미수령', color: 'warning' };
  return { text: statusLabels[row.status], color: row.status === 'reserved' ? 'good' : row.status === 'checked_out' ? 'warning' : 'neutral' };
}

function HistoryDialog({ reservation, close }: { reservation: Reservation; close: () => void }) {
  const [events, setEvents] = useState<ReservationEvent[] | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    api<{ events: ReservationEvent[] }>('/reservations/' + reservation.id + '/events', { signal: controller.signal })
      .then((result) => setEvents(result.events))
      .catch((problem) => { if (!controller.signal.aborted) setError(messageFor(problem)); });
    return () => controller.abort();
  }, [reservation.id]);
  return <Modal title="예약 처리 이력" close={close}>
    <p className="muted history-item">{reservation.equipment}</p>
    {error && <p className="inline-error" role="alert">{error}</p>}
    {!events && !error && <p role="status">이력을 불러오는 중입니다.</p>}
    {events && <ol className="timeline">
      {events.map((event, index) => <li key={index}>
        <span className="timeline-dot" /><strong>{statusLabels[event.action]}</strong>
        <span>{formatDay(event.occurred_at)} {formatTime(event.occurred_at)} · {event.actor}</span>
      </li>)}
    </ol>}
  </Modal>;
}

function ConfirmAction({ item, close, done }: {
  item: { reservation: Reservation; action: Action }; close: () => void; done: (message: string) => void;
}) {
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);
  const { action, reservation } = item;
  async function submit() {
    setError('');
    setPending(true);
    try {
      const { status } = await api<{ status: Reservation['status'] }>('/reservations/' + reservation.id + '/' + action, post());
      done(reservation.equipment + ' · ' + statusLabels[status]);
    } catch (problem) {
      setError(messageFor(problem));
    } finally {
      setPending(false);
    }
  }
  return <Modal title={actionLabels[action]} close={() => { if (!pending) close(); }}>
    <p className="muted">{reservation.equipment} · {formatDay(reservation.starts_at)} {formatTime(reservation.starts_at)}–{formatTime(reservation.ends_at)}</p>
    {error && <p className="inline-error" role="alert">{error}</p>}
    <div className="dialog-actions">
      <button className="button secondary" onClick={close} disabled={pending}>돌아가기</button>
      <button className={action === 'cancel' ? 'button destructive' : 'button primary'} onClick={() => void submit()} disabled={pending}>{pending ? '처리 중' : actionLabels[action]}</button>
    </div>
  </Modal>;
}

export function Reservations({ user, items, updateCatalog, notice, browse }: {
  user: User; items: Equipment[] | null; updateCatalog: () => void;
  notice: (text: string) => void; browse: () => void;
}) {
  const [rows, setRows] = useState<Reservation[] | null>(null);
  const [error, setError] = useState('');
  const [version, setVersion] = useState(0);
  const [filter, setFilter] = useState<Filter>('all');
  const [view, setView] = useState<'loans' | 'equipment'>('loans');
  const [history, setHistory] = useState<Reservation | null>(null);
  const [action, setAction] = useState<{ reservation: Reservation; action: Action } | null>(null);
  const [registration, setRegistration] = useState(false);
  const manager = user.role === 'manager';
  useEffect(() => {
    const controller = new AbortController();
    api<{ reservations: Reservation[] }>('/reservations', { signal: controller.signal }).then((data) => {
      setRows(data.reservations);
      setError('');
    }).catch((problem) => {
      if (!controller.signal.aborted) {
        setRows([]);
        setError(messageFor(problem));
      }
    });
    return () => controller.abort();
  }, [version]);

  const records = rows ?? [];
  const reserved = records.filter((row) => row.status === 'reserved' && !row.expired).length;
  const checkedOut = records.filter((row) => row.status === 'checked_out' && !row.overdue).length;
  const overdue = records.filter((row) => row.overdue).length;
  const shown = records.filter((row) => filter === 'all' || (filter === 'overdue' && row.overdue) ||
    (filter === 'closed' && (row.expired || row.status === 'returned' || row.status === 'cancelled')) ||
    (filter === row.status && !row.overdue && !row.expired));
  const refresh = () => setVersion((value) => value + 1);

  return (
    <section className="management" aria-labelledby="management-title">
      <header className="page-heading">
        <span className="section-kicker">{manager ? '장비실 운영' : '학생 이용 내역'}</span>
        <h1 id="management-title">{manager ? '장비 운영 관리' : '내 예약'}</h1>
        <p>{manager ? '예약된 장비의 인수·반납과 연체를 관리합니다.' : '예약한 장비와 인수·반납 내역을 확인합니다.'}</p>
      </header>
      {manager && <div className="management-tabs" aria-label="관리 메뉴">
        <button className="filter-button" aria-pressed={view === 'loans'} onClick={() => setView('loans')}>예약·반납</button>
        <button className="filter-button" aria-pressed={view === 'equipment'} onClick={() => setView('equipment')}>장비 관리</button>
      </div>}
      {view === 'loans' ? <>
        <div className="stat-grid">
          <div className="stat"><CalendarCheck size={20} /><span>예약됨</span><strong>{rows && !error ? reserved : '—'}</strong></div>
          <div className="stat"><PackageCheck size={20} /><span>대여 중</span><strong>{rows && !error ? checkedOut : '—'}</strong></div>
          <div className="stat stat-alert"><CircleAlert size={20} /><span>연체</span><strong>{rows && !error ? overdue : '—'}</strong></div>
        </div>
        <div className="list-panel">
          <div className="list-head"><h2>예약 내역</h2><div className="filter-list" aria-label="예약 상태 필터">
            {([['all', '전체'], ['reserved', '예약'], ['checked_out', '대여 중'], ['overdue', '연체'], ['closed', '완료']] as const).map(([key, label]) =>
              <button key={key} className="filter-button" aria-pressed={key === filter} onClick={() => setFilter(key)}>{label}</button>)}
          </div></div>
          {error && <div className="empty-state" role="alert"><p>{error}</p><button className="button secondary" onClick={refresh}>다시 불러오기</button></div>}
          {!rows && !error && <div className="empty-state" role="status">예약 내역을 불러오는 중입니다.</div>}
          {rows && shown.length === 0 && !error && <div className="empty-state">
            <Clock3 size={25} /><h3>표시할 예약이 없습니다.</h3>
            {!manager && <button className="button secondary" onClick={browse}>장비 찾아보기</button>}
          </div>}
          {!error && shown.map((row) => {
            const status = badge(row);
            const nextAction = manager ? (row.status === 'checked_out' ? 'return' : row.can_checkout ? 'checkout' : null)
              : row.status === 'reserved' && !row.expired ? 'cancel' : null;
            return <article className="reservation-row" key={row.id} aria-label={row.equipment + ' 예약'}>
              <div><span className="code">{row.code}</span><h3>{row.equipment}</h3>
                <p>{formatDay(row.starts_at)} · {formatTime(row.starts_at)}–{formatTime(row.ends_at)}{manager ? ' · ' + row.borrower : ''}</p>
              </div>
              <span className={'status ' + status.color}><i />{status.text}</span>
              <div className="row-actions">
                <button className="button secondary compact" onClick={() => setHistory(row)}><History size={15} />이력</button>
                {nextAction && <button className="button secondary compact" onClick={() => setAction({ reservation: row, action: nextAction })}>{actionLabels[nextAction]}</button>}
              </div>
            </article>;
          })}
        </div>
      </> : <div className="list-panel">
        <div className="list-head"><h2>등록 장비</h2><button className="button primary compact" onClick={() => setRegistration(true)}><Plus size={17} />장비 등록</button></div>
        {!items || !items.length ? <div className="empty-state">{items ? '등록한 장비가 없습니다.' : '장비 목록을 불러오는 중입니다.'}</div> : items.map((item) => (
          <article className="reservation-row inventory-row" key={item.id}>
            <div><span className="code">{item.code}</span><h3>{item.name}</h3><p>{categories[item.category]} · {item.location}</p></div>
            <span className={'status ' + (item.state === 'ready' ? 'good' : 'warning')}><i />{item.state === 'ready' ? '운영 중' : '점검 중'}</span>
          </article>
        ))}
      </div>}
      {history && <HistoryDialog reservation={history} close={() => setHistory(null)} />}
      {action && <ConfirmAction item={action} close={() => setAction(null)} done={(text) => {
        setAction(null); refresh(); updateCatalog(); notice(text);
      }} />}
      {registration && <RegisterDialog close={() => setRegistration(false)} onRegistered={() => {
        setRegistration(false); updateCatalog(); notice('장비를 등록했습니다.');
      }} />}
    </section>
  );
}
