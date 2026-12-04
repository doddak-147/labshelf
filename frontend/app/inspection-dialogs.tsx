'use client';

import { FormEvent, useEffect, useState } from 'react';
import {
  Action, ApiError, Equipment, HOUR, Inspection, Reservation, actionLabels, api, dateKey, formatDay,
  formatTime, messageFor, parseAccessories, post, statusLabels,
} from './client';
import { Modal } from './dialogs';

export function InspectionDialog({ reservation, action, close, done }: {
  reservation: Reservation; action: Exclude<Action, 'cancel'>; close: () => void; done: (message: string) => void;
}) {
  const [parts, setParts] = useState<string[] | null>(null);
  const [missing, setMissing] = useState<string[]>([]);
  const [condition, setCondition] = useState<Inspection['condition']>('normal');
  const [maintenance, setMaintenance] = useState(false);
  const [version, setVersion] = useState(0);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [loadFailed, setLoadFailed] = useState(false);
  const [defaultEnd] = useState(() => new Date(Date.now() + 2 * HOUR).toISOString());
  const needInspection = action === 'return' && (condition === 'damaged' || missing.length > 0);
  const path = '/reservations/' + reservation.id;

  useEffect(() => {
    const controller = new AbortController();
    api<{ expected_accessories: string[] }>(path + '/inspection', { signal: controller.signal })
      .then((response) => {
        setParts(response.expected_accessories);
        setMissing((current) => current.filter((part) => response.expected_accessories.includes(part)));
      })
      .catch((problem) => {
        if (!controller.signal.aborted) {
          setError(messageFor(problem));
          setLoadFailed(true);
        }
      });
    return () => controller.abort();
  }, [path, version]);

  function reload() {
    setError('');
    setParts(null);
    setLoadFailed(false);
    setVersion((value) => value + 1);
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || !parts) return;
    const form = new FormData(event.currentTarget);
    setError('');
    setBusy(true);
    try {
      const result = await api<{ status: Reservation['status']; maintenance_id?: number; affected_count?: number }>(
        path + '/' + action, post({
          expected_accessories: parts, missing_accessories: missing, condition, note: form.get('note'),
          maintenance_until: needInspection && maintenance ? String(form.get('end')) + ':00+09:00' : null,
        }),
      );
      const maintenanceNote = result.maintenance_id ? ' · 점검 등록, 영향받는 예약 ' + result.affected_count + '건' : '';
      done(reservation.equipment + ' · ' + statusLabels[result.status] + maintenanceNote);
    } catch (problem) {
      setError(messageFor(problem));
      if (problem instanceof ApiError && problem.code === 'inspection_changed') {
        setParts(null);
        setLoadFailed(true);
      }
    } finally {
      setBusy(false);
    }
  }

  return <Modal title={actionLabels[action]} close={() => { if (!busy) close(); }}>
    <p className="muted tool-description">{reservation.equipment} · {formatDay(reservation.starts_at)} {formatTime(reservation.starts_at)}–{formatTime(reservation.ends_at)}</p>
    <form className="form-stack" onSubmit={submit}>
      <fieldset className="checklist" disabled={busy || !parts}>
        <legend>구성품 확인</legend>
        {!parts && !loadFailed && <p className="muted" role="status">구성품을 불러오는 중입니다.</p>}
        {parts?.length === 0 && <p className="muted">등록된 구성품이 없습니다.</p>}
        {!!parts?.length && <>
          <p className="muted">누락된 구성품을 선택하세요.</p>
          {parts.map((part) => <label className="check-control" key={part}>
            <input type="checkbox" checked={missing.includes(part)} onChange={(event) => {
              setMissing(event.target.checked ? [...missing, part] : missing.filter((name) => name !== part));
            }} />
            {part}
          </label>)}
        </>}
      </fieldset>
      <label>장비 상태
        <select value={condition} disabled={busy || !parts} onChange={(event) => setCondition(event.target.value as Inspection['condition'])}>
          <option value="normal">정상</option><option value="damaged">파손</option>
        </select>
      </label>
      <label>관리자 메모 (선택)
        <textarea name="note" rows={2} maxLength={300} disabled={busy || !parts} />
      </label>
      {needInspection && <div className="maintenance-choice">
        <label className="check-control"><input type="checkbox" checked={maintenance} disabled={busy || !parts}
          onChange={(event) => setMaintenance(event.target.checked)} /> 반납 후 바로 점검 등록</label>
        {maintenance && <label>점검 종료 시각 (KST)
          <input name="end" type="datetime-local" defaultValue={dateKey(defaultEnd) + 'T' + formatTime(defaultEnd)}
            required disabled={busy || !parts} />
        </label>}
      </div>}
      {error && <p className="inline-error" role="alert">{error}</p>}
      {loadFailed && <button className="button secondary" type="button" onClick={reload}>구성품 다시 불러오기</button>}
      <div className="dialog-actions">
        <button className="button secondary" type="button" onClick={close} disabled={busy}>돌아가기</button>
        <button className="button primary" disabled={busy || !parts}>{busy ? '처리 중' : actionLabels[action]}</button>
      </div>
    </form>
  </Modal>;
}

export function AccessoriesDialog({ item, close, done }: { item: Equipment; close: () => void; done: () => void }) {
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError('');
    try {
      await api('/equipment/' + item.id + '/accessories', {
        ...post({ accessories: parseAccessories(String(form.get('parts'))) }), method: 'PATCH',
      });
      done();
    } catch (problem) {
      setError(messageFor(problem));
    } finally {
      setBusy(false);
    }
  }

  return <Modal title="구성품 편집" close={() => { if (!busy) close(); }}>
    <p className="muted tool-description">{item.name} · {item.code}</p>
    <form className="form-stack" onSubmit={submit}>
      <label>구성품 목록
        <textarea name="parts" rows={4} maxLength={600} defaultValue={item.accessories.join('\n')} disabled={busy} />
      </label>
      <p className="muted">쉼표나 줄바꿈으로 구분해 최대 12개를 입력하세요.</p>
      {error && <p className="inline-error" role="alert">{error}</p>}
      <button className="button primary" disabled={busy}>{busy ? '저장 중' : '구성품 저장'}</button>
    </form>
  </Modal>;
}
