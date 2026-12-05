'use client';

import { CalendarCheck, CircleAlert, Clock3, History, PackageCheck, Plus, Wrench } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { AutomationStatus } from './automation-status';
import { Action, Equipment, Reservation, ReservationEvent, Session, User, actionLabels, api, blockLabels, categories, dateKey, formatDay, formatTime, messageFor, post, statusLabels } from './client';
import { BookingDialog, Modal, RegisterDialog } from './dialogs';
import { AccessoriesDialog, InspectionDialog } from './inspection-dialogs';
import { MaintenanceDialog, ReplacementDialog } from './operations-dialogs';

type Filter = 'all' | 'reserved' | 'checked_out' | 'overdue' | 'blocked' | 'closed';

function badge(row: Reservation) {
  if (row.overdue) return { text: '연체', color: 'danger' };
  if (row.blocked_by) return { text: '인수 보류', color: 'warning' };
  if (row.expired) return { text: '인수 기한 경과', color: 'warning' };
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
        {event.note && <p className="timeline-note">{event.note}</p>}
        {event.inspection && <div className="timeline-checklist">
          <p>장비 상태 · {event.inspection.condition === 'normal' ? '정상' : '파손'}</p>
          {event.inspection.expected_accessories.length > 0 && <p>
            구성품 {event.inspection.expected_accessories.length}개 중 {event.inspection.missing_accessories.length > 0
              ? '누락 ' + event.inspection.missing_accessories.join(', ') : '누락 없음'}
          </p>}
          {event.inspection.note && <p>관리자 메모 · {event.inspection.note}</p>}
        </div>}
      </li>)}
    </ol>}
  </Modal>;
}

function CancelDialog({ reservation, close, done }: {
  reservation: Reservation; close: () => void; done: (message: string) => void;
}) {
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);
  async function submit() {
    setError('');
    setPending(true);
    try {
      const { status } = await api<{ status: Reservation['status'] }>('/reservations/' + reservation.id + '/cancel', post());
      done(reservation.equipment + ' · ' + statusLabels[status]);
    } catch (problem) {
      setError(messageFor(problem));
    } finally {
      setPending(false);
    }
  }
  return <Modal title="예약 취소" close={() => { if (!pending) close(); }}>
    <p className="muted">{reservation.equipment} · {formatDay(reservation.starts_at)} {formatTime(reservation.starts_at)}–{formatTime(reservation.ends_at)}</p>
    {error && <p className="inline-error" role="alert">{error}</p>}
    <div className="dialog-actions">
      <button className="button secondary" onClick={close} disabled={pending}>돌아가기</button>
      <button className="button destructive" onClick={() => void submit()} disabled={pending}>{pending ? '처리 중' : '예약 취소'}</button>
    </div>
  </Modal>;
}

export function Reservations({ user, dates, items, target, updateCatalog, notice, browse, onCancelled }: {
  user: User; dates: Session['window']; items: Equipment[] | null; target: number | null; updateCatalog: () => void;
  notice: (text: string) => void; browse: () => void; onCancelled: (reservation: Reservation) => void;
}) {
  const [rows, setRows] = useState<Reservation[] | null>(null);
  const [error, setError] = useState('');
  const [version, setVersion] = useState(0);
  const [filter, setFilter] = useState<Filter>('all');
  const [view, setView] = useState<'loans' | 'equipment'>('loans');
  const [history, setHistory] = useState<Reservation | null>(null);
  const [action, setAction] = useState<{ reservation: Reservation; action: Action } | null>(null);
  const [rescheduling, setRescheduling] = useState<Reservation | null>(null);
  const [registration, setRegistration] = useState(false);
  const [accessories, setAccessories] = useState<Equipment | null>(null);
  const [maintenance, setMaintenance] = useState<Equipment | null>(null);
  const [replacement, setReplacement] = useState<{ id: number; equipment: string } | null>(null);
  const manager = user.role === 'manager';
  const targetRow = useRef<HTMLElement>(null);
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
  const blocked = records.filter((row) => row.blocked_by).length;
  const shown = records.filter((row) => filter === 'all' || (filter === 'overdue' && row.overdue) ||
    (filter === 'blocked' && row.blocked_by) || (filter === 'closed' && (
      row.expired || ['returned', 'cancelled', 'no_show', 'unfulfilled'].includes(row.status))) ||
    (filter === row.status && !row.overdue && !row.expired));
  const hasTarget = shown.some((row) => row.id === target);
  useEffect(() => {
    if (hasTarget) targetRow.current?.scrollIntoView({ block: 'nearest' });
  }, [hasTarget, target]);
  const refresh = () => setVersion((value) => value + 1);
  const actionDone = (text: string) => {
    setAction(null); refresh(); updateCatalog(); notice(text);
  };

  return (
    <section className="management" aria-labelledby="management-title">
      <header className="page-heading">
        <span className="section-kicker">{manager ? '장비실 운영' : '학생 이용 내역'}</span>
        <h1 id="management-title">{manager ? '장비 운영 관리' : '내 예약'}</h1>
        <p>{manager ? '예약된 장비의 인수·반납과 연체를 관리합니다.' : '예약한 장비와 인수·반납 내역을 확인합니다.'}</p>
      </header>
      {manager && <AutomationStatus />}
      {manager && <div className="management-tabs" aria-label="관리 메뉴">
        <button className="filter-button" aria-pressed={view === 'loans'} onClick={() => setView('loans')}>예약·반납</button>
        <button className="filter-button" aria-pressed={view === 'equipment'} onClick={() => setView('equipment')}>장비 관리</button>
      </div>}
      {view === 'loans' ? <>
        <div className="stat-grid">
          <div className="stat"><CalendarCheck size={20} /><span>예약됨</span><strong>{rows && !error ? reserved : '—'}</strong></div>
          <div className="stat"><PackageCheck size={20} /><span>대여 중</span><strong>{rows && !error ? checkedOut : '—'}</strong></div>
          <div className="stat stat-alert"><CircleAlert size={20} /><span>연체</span><strong>{rows && !error ? overdue : '—'}</strong></div>
          <div className="stat"><Wrench size={20} /><span>인수 보류</span><strong>{rows && !error ? blocked : '—'}</strong></div>
        </div>
        <div className="list-panel">
          <div className="list-head"><h2>예약 내역</h2><div className="filter-list" aria-label="예약 상태 필터">
            {([['all', '전체'], ['reserved', '예약'], ['checked_out', '대여 중'], ['overdue', '연체'], ['blocked', '인수 보류'], ['closed', '완료']] as const).map(([key, label]) =>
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
            return <article className={'reservation-row' + (row.id === target ? ' targeted-row' : '')}
              key={row.id} ref={row.id === target ? targetRow : undefined} aria-label={row.equipment + ' 예약'}>
              <div><span className="code">{row.code}</span><h3>{row.equipment}</h3>
                <p>{formatDay(row.starts_at)} · {formatTime(row.starts_at)}–{formatTime(row.ends_at)}{manager ? ' · ' + row.borrower : ''}</p>
                {row.blocked_by && <p className="pickup-reason">{blockLabels[row.blocked_by]}</p>}
                {row.status === 'reserved' && !row.expired && <p>인수 기한 {formatTime(row.pickup_due_at)} KST</p>}
              </div>
              <span className={'status ' + status.color}><i />{status.text}</span>
              <div className="row-actions">
                <button className="button secondary compact" onClick={() => setHistory(row)}><History size={15} />이력</button>
                {!manager && row.status === 'reserved' && !row.expired && <button className="button secondary compact"
                  onClick={() => setRescheduling(row)}>시간 변경</button>}
                {nextAction && <button className="button secondary compact" onClick={() => setAction({ reservation: row, action: nextAction })}>{actionLabels[nextAction]}</button>}
                {manager && row.status === 'reserved' && !row.expired && <button className="button secondary compact" onClick={() => setReplacement(row)}>
                  {row.blocked_by ? '대체 장비 배정' : '장비 변경'}
                </button>}
              </div>
            </article>;
          })}
        </div>
      </> : <div className="list-panel">
        <div className="list-head"><h2>등록 장비</h2><button className="button primary compact" onClick={() => setRegistration(true)}><Plus size={17} />장비 등록</button></div>
        {!items || !items.length ? <div className="empty-state">{items ? '등록한 장비가 없습니다.' : '장비 목록을 불러오는 중입니다.'}</div> : items.map((item) => (
          <article className="reservation-row inventory-row" key={item.id}>
            <div><span className="code">{item.code}</span><h3>{item.name}</h3>
              <p>{categories[item.category]} · {item.location} · 구성품 {item.accessories.length}개</p></div>
            <span className={'status ' + (item.state === 'ready' ? 'good' : 'warning')}><i />{item.state === 'ready' ? '운영 중' : '점검 중'}</span>
            <div className="row-actions">
              <button className="button secondary compact" onClick={() => setAccessories(item)} aria-label={item.name + ' 구성품 편집'}>구성품 편집</button>
              <button className="button secondary compact" onClick={() => setMaintenance(item)} aria-label={item.name + ' 점검 일정'}>점검 일정</button>
            </div>
          </article>
        ))}
      </div>}
      {history && <HistoryDialog reservation={history} close={() => setHistory(null)} />}
      {action && (action.action === 'cancel'
        ? <CancelDialog reservation={action.reservation} close={() => setAction(null)} done={(text) => {
          onCancelled(action.reservation);
          actionDone(text);
        }} />
        : <InspectionDialog reservation={action.reservation} action={action.action} close={() => setAction(null)} done={actionDone} />)}
      {rescheduling && <BookingDialog reservation={rescheduling}
        equipment={{ id: rescheduling.equipment_id, name: rescheduling.equipment, code: rescheduling.code, location: rescheduling.location }}
        initialDate={dateKey(rescheduling.starts_at)} initialStart={rescheduling.starts_at} dates={dates}
        close={() => setRescheduling(null)} onBooked={() => {
          setRescheduling(null); refresh(); updateCatalog(); notice('예약 시간을 변경했습니다.');
        }} />}
      {registration && <RegisterDialog close={() => setRegistration(false)} onRegistered={() => {
        setRegistration(false); updateCatalog(); notice('장비를 등록했습니다.');
      }} />}
      {accessories && <AccessoriesDialog item={accessories} close={() => setAccessories(null)} done={() => {
        setAccessories(null); updateCatalog(); notice('장비 구성품을 저장했습니다.');
      }} />}
      {maintenance && <MaintenanceDialog item={maintenance} close={() => setMaintenance(null)} updated={(text) => {
        refresh(); updateCatalog(); notice(text);
      }} replace={(row) => { setMaintenance(null); setReplacement(row); }} />}
      {replacement && <ReplacementDialog reservation={replacement} close={() => setReplacement(null)} done={(text) => {
        setReplacement(null); setFilter('all'); refresh(); updateCatalog(); notice(text);
      }} />}
    </section>
  );
}
