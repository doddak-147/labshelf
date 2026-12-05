'use client';

import { Activity } from 'lucide-react';
import { useEffect, useState } from 'react';
import { BASE_PATH, formatDay } from './client';

const labels = {
  ok: '정상',
  starting: '첫 실행 대기',
  failed: '실행 실패',
  stale: '상태 갱신 지연',
  disabled: '자동 처리 꺼짐',
};

type AutomationReport = { status: keyof typeof labels; last_success_at: string | null };

const timeWithSeconds = new Intl.DateTimeFormat('en-GB', {
  timeZone: 'Asia/Seoul', hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
});

export function AutomationStatus() {
  const [report, setReport] = useState<AutomationReport | null>(null);
  const [error, setError] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    async function load() {
      try {
        const response = await fetch(BASE_PATH + '/api/health/automation', {
          cache: 'no-store', signal: controller.signal,
        });
        if (!response.ok && response.status !== 503) throw Error('Automation status unavailable');
        const data: AutomationReport = await response.json();
        if (!data || !Object.hasOwn(labels, data.status)) throw Error('Unknown automation status');
        if (!controller.signal.aborted) {
          setReport(data);
          setError(false);
        }
      } catch {
        if (!controller.signal.aborted) setError(true);
      }
    }
    void load();
    const interval = window.setInterval(() => void load(), 20_000);
    return () => { window.clearInterval(interval); controller.abort(); };
  }, []);

  const label = error ? '상태 조회 실패' : report ? labels[report.status] : '확인 중';
  const tone = error || report?.status === 'failed' ? 'danger' : report?.status === 'ok' ? 'good' : 'neutral';
  return <section className="automation-panel" aria-label="자동 처리 상태">
    <div className="automation-title"><Activity size={17} aria-hidden="true" /><strong>자동 처리 상태</strong></div>
    <span className={'status ' + tone}><i />{label}</span>
    {report?.last_success_at && <p className="muted">
      마지막 성공 <time dateTime={report.last_success_at}>
        {formatDay(report.last_success_at)} {timeWithSeconds.format(new Date(report.last_success_at))} KST
      </time>
    </p>}
  </section>;
}
