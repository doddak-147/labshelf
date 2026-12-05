'use client';

import { CalendarClock, CalendarDays, ChevronDown, Clock3, DoorOpen, LibraryBig, PackageSearch, RotateCcw, Settings2, UserRound } from 'lucide-react';
import { CSSProperties, useEffect, useRef, useState } from 'react';
import { Catalog } from './catalog';
import { ApiError, BASE_PATH, DemoRole, Equipment, Session, User, addDays, api, dateKey, formatTime, messageFor, post } from './client';
import { BookingDialog, Modal, SignIn } from './dialogs';
import { CalendarDialog } from './operations-dialogs';
import { Reservations } from './reservations';
import { NotificationMenu, WaitlistJoin, WaitlistView } from './waitlist';

type Page = 'catalog' | 'mine' | 'operations' | 'waitlist';
type GearSelection = { item: Equipment; day: string; start?: string; intent?: 'waitlist' };
type Guide = { step: 'join' | 'cancel' | 'claim' | 'done'; camera: Equipment; day: string; entryId: number | null };

const guideText = {
  join: '학생 B로 미러리스 카메라의 14시 일정에 대기 신청하세요.',
  cancel: '학생 A의 내 예약에서 미러리스 카메라 예약을 취소하세요.',
  claim: '학생 B의 빈자리 알림을 눌러 예약을 확정하세요.',
  done: '빈자리가 대기 학생에게 넘어가 새 예약이 확정됐습니다.',
};

export default function Home() {
  const [info, setInfo] = useState<Session | null>(null);
  const [page, setPage] = useState<Page>('catalog');
  const [date, setDate] = useState('');
  const [items, setItems] = useState<Equipment[] | null>(null);
  const [problem, setProblem] = useState('');
  const [version, setVersion] = useState(0);
  const [signIn, setSignIn] = useState(false);
  const [roleBusy, setRoleBusy] = useState(false);
  const [selection, setSelection] = useState<GearSelection | null>(null);
  const [calendar, setCalendar] = useState<Equipment | null>(null);
  const [guide, setGuide] = useState<Guide | null>(null);
  const [guideIntro, setGuideIntro] = useState(false);
  const [guideError, setGuideError] = useState('');
  const [notificationsOpen, setNotificationsOpen] = useState(false);
  const [resetDialog, setResetDialog] = useState(false);
  const [resetError, setResetError] = useState('');
  const [notice, setNotice] = useState('');
  const [target, setTarget] = useState<number | null>(null);
  const [sessionVersion, setSessionVersion] = useState(0);
  const afterSignIn = useRef<Page>('catalog');
  const pendingGear = useRef<GearSelection | null>(null);
  const roleMenu = useRef<HTMLDetailsElement>(null);
  const me = info?.user;

  useEffect(() => {
    const controller = new AbortController();
    api<Session>('/session', { signal: controller.signal }).then((received) => {
      setInfo(received);
      setDate((current) => current >= received.window.today && current <= received.window.last_date
        ? current : received.window.suggested);
      setProblem('');
    }).catch((error) => {
      if (!controller.signal.aborted) setProblem(messageFor(error));
    });
    return () => controller.abort();
  }, [sessionVersion]);

  useEffect(() => {
    if (!date || !info) return;
    const controller = new AbortController();
    api<{ equipment: Equipment[] }>('/equipment?day=' + date, { signal: controller.signal }).then((data) => {
      setItems(data.equipment);
      setProblem('');
    }).catch((error) => {
      if (controller.signal.aborted) return;
      if (error instanceof ApiError && error.code === 'demo_refresh') {
        setItems(null);
        setInfo(null);
        setPage('catalog');
      }
      setProblem(messageFor(error));
    });
    return () => controller.abort();
  }, [date, version, info]);

  const refreshCatalog = () => setVersion((count) => count + 1);
  function retryCatalog() {
    if (date && info) refreshCatalog();
    else setSessionVersion((count) => count + 1);
  }
  function goto(next: Page, identifier: number | null = null) {
    setTarget(identifier);
    setPage(next);
    window.scrollTo({ top: 0, behavior: 'instant' });
  }
  function loginTo(next: Page) {
    afterSignIn.current = next;
    setSignIn(true);
  }
  function onSignedIn(user: User, destination?: Page) {
    setInfo((current) => current && { ...current, user });
    setSignIn(false);
    if (pendingGear.current && user.role === 'student') setSelection(pendingGear.current);
    pendingGear.current = null;
    const desired = destination ?? afterSignIn.current;
    goto(user.role === 'manager' ? 'operations' : desired === 'operations' ? 'mine' : desired);
    afterSignIn.current = 'catalog';
  }
  async function switchRole(role: DemoRole, destination?: Page) {
    if (roleBusy) return false;
    if (me?.role === 'manager' && role === 'manager') {
      roleMenu.current?.removeAttribute('open');
      goto('operations');
      return true;
    }
    setRoleBusy(true);
    setNotice('');
    try {
      const { user } = await api<{ user: User }>('/session/demo', post({ role }));
      onSignedIn(user, destination);
      roleMenu.current?.removeAttribute('open');
      return true;
    } catch (error) {
      setNotice(messageFor(error));
      return false;
    } finally {
      setRoleBusy(false);
    }
  }
  async function signOut() {
    setRoleBusy(true);
    try {
      await api('/session', { method: 'DELETE' });
      setInfo((current) => current && { ...current, user: null });
      setGuide(null);
      setNotificationsOpen(false);
      roleMenu.current?.removeAttribute('open');
      setNotice('로그아웃했습니다.');
      goto('catalog');
    } catch (error) {
      setNotice(messageFor(error));
    } finally {
      setRoleBusy(false);
    }
  }
  async function resetDemo() {
    if (roleBusy || !me) return;
    setRoleBusy(true);
    setResetError('');
    try {
      const demo = await api<Session>('/session/demo/reset', post({ role: me.role }));
      setItems(null);
      setInfo(demo);
      setDate(demo.window.suggested);
      setGuide(null);
      setNotificationsOpen(false);
      setResetDialog(false);
      roleMenu.current?.removeAttribute('open');
      setNotice('이 브라우저의 데모를 새로 시작했습니다.');
    } catch (error) {
      setResetError(messageFor(error));
    } finally {
      setRoleBusy(false);
    }
  }
  async function startGuide() {
    if (roleBusy) return;
    setRoleBusy(true);
    setGuideError('');
    setNotice('');
    try {
      const demo = await api<Session>('/session/demo/reset', post({ role: 'student_peer' }));
      const day = addDays(demo.window.today, 1);
      setInfo(demo);
      setDate(day);
      setItems(null);
      setGuide(null);
      const result = await api<{ equipment: Equipment[] }>('/equipment?day=' + day);
      const camera = result.equipment.find((item) => item.code === 'CM-001');
      if (!camera) throw new ApiError('체험용 카메라를 찾을 수 없습니다.');
      setItems(result.equipment);
      setNotificationsOpen(false);
      setGuide({ step: 'join', camera, day, entryId: null });
      setGuideIntro(false);
      goto('catalog');
      setCalendar(camera);
    } catch (error) {
      setGuideError(messageFor(error));
    } finally {
      setRoleBusy(false);
    }
  }
  async function guideNext() {
    if (!guide) return;
    if (guide.step === 'join') {
      if (await switchRole('student_peer', 'catalog')) {
        setDate(guide.day);
        setCalendar(guide.camera);
      }
    }
    if (guide.step === 'cancel') await switchRole('student', 'mine');
    if (guide.step === 'claim' && await switchRole('student_peer', 'waitlist')) setNotificationsOpen(true);
  }
  function navigate(next: Page) {
    if ((next === 'mine' || next === 'waitlist') && me?.role !== 'student') {
      if (me && info?.demo_enabled) void switchRole('student');
      else loginTo('mine');
      return;
    }
    if (next === 'operations' && me?.role !== 'manager') {
      if (info?.demo_enabled) void switchRole('manager');
      else loginTo('operations');
      return;
    }
    goto(next);
  }
  function book(item: Equipment, day = date, start?: string, intent?: 'waitlist') {
    setCalendar(null);
    if (me?.role === 'student') {
      setSelection({ item, day, start, intent });
      return;
    }
    if (me && !info?.demo_enabled) {
      setNotice('학생 계정으로 로그인한 뒤 예약할 수 있습니다.');
      return;
    }
    pendingGear.current = { item, day, start, intent };
    loginTo('catalog');
  }

  const navItems = [
    { key: 'catalog', label: '장비 찾기', icon: PackageSearch },
    ...(me?.role !== 'manager' || info?.demo_enabled ? [{ key: 'mine', label: '내 예약', icon: CalendarDays }] : []),
    ...(me?.role === 'student' ? [{ key: 'waitlist', label: '예약 대기', icon: CalendarClock }] : []),
    ...(me?.role === 'manager' || info?.demo_enabled ? [{ key: 'operations', label: '운영 관리', icon: Settings2 }] : []),
  ] as { key: Page; label: string; icon: typeof PackageSearch }[];

  return (
    <div className="app-shell" style={{
      '--hero-image': 'url(' + BASE_PATH + '/images/hero.png)',
      '--equipment-image': 'url(' + BASE_PATH + '/images/equipment.png)',
    } as CSSProperties}>
      <a href="#main-content" className="skip-link">본문으로 건너뛰기</a>
      <aside className="sidebar">
        <button className="brand" onClick={() => goto('catalog')}>
          <span className="brand-icon"><LibraryBig size={23} strokeWidth={1.9} /></span>
          <span><strong>LabShelf</strong><small>실습 장비 대여</small></span>
        </button>
        <nav aria-label="메인 메뉴">
          {navItems.map(({ key, label, icon: Icon }) => <button className="nav-link" key={key} aria-current={page === key ? 'page' : undefined} onClick={() => navigate(key)}><Icon size={19} />{label}</button>)}
        </nav>
        <div className="sidebar-hours">
          <span className="clock-icon"><Clock3 size={17} /></span>
          <div><strong>장비실 운영시간</strong><p>09:00–18:00 <span>KST</span></p></div>
        </div>
      </aside>
      <div className="main-column">
        <header className="topbar">
          <div className="topbar-title"><span className="topbar-mobile-icon"><LibraryBig size={20} /></span>{navItems.find((item) => item.key === page)?.label ?? '장비 찾기'}</div>
          <div className="topbar-actions">
          {me && <NotificationMenu key={me.id} open={notificationsOpen} setOpen={setNotificationsOpen} go={(item) => {
            if (item.kind === 'waitlist_offer') goto('waitlist', item.waitlist_id);
            else goto(me.role === 'manager' ? 'operations' : 'mine', item.reservation_id);
          }} />}
          {me ? <details className="role-menu" ref={roleMenu}>
            <summary><span className="avatar"><UserRound size={17} /></span><span className="role-label">{me.display_name}</span><ChevronDown size={15} /></summary>
            <div className="role-options">
              {info?.demo_enabled && <>
                <button type="button" onClick={() => void switchRole('student')} disabled={roleBusy}>학생으로 전환</button>
                <button type="button" onClick={() => void switchRole('student_peer')} disabled={roleBusy}>다른 학생으로 전환</button>
                <button type="button" onClick={() => void switchRole('manager')} disabled={roleBusy}>관리자로 전환</button>
                <button type="button" onClick={() => { setResetError(''); setResetDialog(true); }} disabled={roleBusy}><RotateCcw size={15} />데모 초기화</button>
              </>}
              <button type="button" onClick={() => void signOut()} disabled={roleBusy}><DoorOpen size={16} />로그아웃</button>
            </div>
          </details> : <button className="button secondary compact" disabled={!info} onClick={() => {
            pendingGear.current = null; loginTo('catalog');
          }}><UserRound size={17} />로그인</button>}
          </div>
        </header>
        <main className="main-content" id="main-content">
          {notice && <div className="notice" role="status">
            <span>{notice}</span><button type="button" aria-label="안내 닫기" onClick={() => setNotice('')}>닫기</button>
          </div>}
          {guide && <section className="guide-panel" aria-label="대기열 체험 안내">
            <div role="status">
              <strong>{guide.step === 'done' ? '대기열 체험 완료' : '대기열 체험'}</strong>
              <p>{guideText[guide.step]}</p>
            </div>
            <div className="row-actions">
              {guide.step !== 'done' && <button className="button primary compact" disabled={roleBusy} onClick={() => void guideNext()}>
                {guide.step === 'join' ? '카메라 일정 열기' : guide.step === 'cancel' ? '학생 A 예약 열기' : '학생 B 알림 열기'}
              </button>}
              <button className="button secondary compact" onClick={() => setGuide(null)}>
                {guide.step === 'done' ? '닫기' : '체험 안내 닫기'}
              </button>
            </div>
          </section>}
          {page === 'catalog' ? <Catalog items={items} date={date} window={info?.window} setDate={(day) => {
            setItems(null); setDate(day);
          }} book={book} viewCalendar={setCalendar} error={problem} retry={retryCatalog}
            guidedDemo={info?.demo_enabled ? () => { setGuideError(''); setGuideIntro(true); } : undefined} />
            : page === 'waitlist' && me?.role === 'student'
              ? <WaitlistView key={me.id} target={target} browse={() => goto('catalog')} updated={refreshCatalog} claimed={(entry, id) => {
                if (guide?.step === 'claim' && entry.id === guide.entryId) setGuide({ ...guide, step: 'done' });
                setNotice(entry.equipment + ' 예약이 확정됐습니다.'); refreshCatalog(); goto('mine', id);
              }} />
              : me && info && <Reservations key={me.id + ':' + page} target={target} user={me} dates={info.window} items={items}
                updateCatalog={refreshCatalog} notice={setNotice} browse={() => goto('catalog')} onCancelled={(row) => {
                  if (guide?.step === 'cancel' && row.equipment_id === guide.camera.id &&
                    dateKey(row.starts_at) === guide.day && formatTime(row.starts_at) === '14:00') {
                    setGuide({ ...guide, step: 'claim' });
                  }
                }} />}
        </main>
      </div>
      {signIn && <SignIn allowDemo={info?.demo_enabled ?? false} close={() => {
        setSignIn(false); pendingGear.current = null;
      }} onSuccess={onSignedIn} />}
      {calendar && info && <CalendarDialog equipment={calendar} initialDay={date} dates={info.window} close={() => setCalendar(null)} choose={book}
        waitlist={(item, day, start) => book(item, day, start, 'waitlist')} />}
      {selection?.intent === 'waitlist' && selection.start && <WaitlistJoin item={selection.item} start={selection.start}
        close={() => setSelection(null)} done={(entry) => {
          if (guide?.step === 'join' && selection.item.id === guide.camera.id &&
            dateKey(entry.starts_at) === guide.day && formatTime(entry.starts_at) === '14:00') {
            setGuide({ ...guide, step: 'cancel', entryId: entry.id });
          }
          setSelection(null); setNotice('대기 신청을 등록했습니다.'); goto('waitlist');
        }} />}
      {selection && selection.intent !== 'waitlist' && info && <BookingDialog equipment={selection.item} initialDate={selection.day} initialStart={selection.start}
        dates={info.window} close={() => setSelection(null)} onBooked={(day) => {
        setNotice(selection.item.name + ' 예약이 확정됐습니다.'); setSelection(null); setDate(day); refreshCatalog(); goto('mine');
      }} />}
      {resetDialog && <Modal title="데모 초기화" close={() => { if (!roleBusy) setResetDialog(false); }}>
        <p className="muted">이 브라우저에서 새 가상 장비와 예약으로 다시 시작합니다.</p>
        {resetError && <p className="inline-error" role="alert">{resetError}</p>}
        <div className="dialog-actions">
          <button className="button secondary" onClick={() => setResetDialog(false)} disabled={roleBusy}>돌아가기</button>
          <button className="button primary" onClick={() => void resetDemo()} disabled={roleBusy}>새 데모 시작</button>
        </div>
      </Modal>}
      {guideIntro && <Modal title="대기열 체험" close={() => { if (!roleBusy) setGuideIntro(false); }}>
        <p className="muted">새 가상 데모에서 학생 B로 대기를 신청하고, 학생 A의 예약을 취소한 뒤 빈자리를 확정합니다.</p>
        {guideError && <p className="inline-error" role="alert">{guideError}</p>}
        <div className="dialog-actions">
          <button className="button primary" onClick={() => void startGuide()} disabled={roleBusy}>
            {roleBusy ? '체험 준비 중' : '새 체험 시작'}
          </button>
        </div>
      </Modal>}
    </div>
  );
}
