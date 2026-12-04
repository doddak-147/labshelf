'use client';

import { CalendarDays, ChevronDown, Clock3, DoorOpen, LibraryBig, PackageSearch, RotateCcw, Settings2, UserRound } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { Catalog } from './catalog';
import { ApiError, Equipment, Role, Session, User, api, messageFor, post } from './client';
import { BookingDialog, Modal, SignIn } from './dialogs';
import { CalendarDialog } from './operations-dialogs';
import { Reservations } from './reservations';

type Page = 'catalog' | 'mine' | 'operations';
type GearSelection = { item: Equipment; day: string; start?: string };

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
  const [resetDialog, setResetDialog] = useState(false);
  const [resetError, setResetError] = useState('');
  const [notice, setNotice] = useState('');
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
  function goto(next: Page) {
    setPage(next);
    window.scrollTo({ top: 0, behavior: 'instant' });
  }
  function loginTo(next: Page) {
    afterSignIn.current = next;
    setSignIn(true);
  }
  function onSignedIn(user: User) {
    setInfo((current) => current && { ...current, user });
    setSignIn(false);
    if (pendingGear.current && user.role === 'student') setSelection(pendingGear.current);
    pendingGear.current = null;
    const desired = afterSignIn.current;
    goto(user.role === 'manager' ? 'operations' : desired === 'operations' ? 'mine' : desired);
    afterSignIn.current = 'catalog';
  }
  async function switchRole(role: Role) {
    if (roleBusy) return;
    if (me?.role === role) {
      roleMenu.current?.removeAttribute('open');
      goto(role === 'manager' ? 'operations' : 'catalog');
      return;
    }
    setRoleBusy(true);
    setNotice('');
    try {
      const { user } = await api<{ user: User }>('/session/demo', post({ role }));
      onSignedIn(user);
      roleMenu.current?.removeAttribute('open');
    } catch (error) {
      setNotice(messageFor(error));
    } finally {
      setRoleBusy(false);
    }
  }
  async function signOut() {
    setRoleBusy(true);
    try {
      await api('/session', { method: 'DELETE' });
      setInfo((current) => current && { ...current, user: null });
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
      setResetDialog(false);
      roleMenu.current?.removeAttribute('open');
      setNotice('이 브라우저의 데모를 새로 시작했습니다.');
    } catch (error) {
      setResetError(messageFor(error));
    } finally {
      setRoleBusy(false);
    }
  }
  function navigate(next: Page) {
    if (next === 'mine' && me?.role !== 'student') {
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
  function book(item: Equipment, day = date, start?: string) {
    setCalendar(null);
    if (me?.role === 'student') {
      setSelection({ item, day, start });
      return;
    }
    if (me && !info?.demo_enabled) {
      setNotice('학생 계정으로 로그인한 뒤 예약할 수 있습니다.');
      return;
    }
    pendingGear.current = { item, day, start };
    loginTo('catalog');
  }

  const navItems = [
    { key: 'catalog', label: '장비 찾기', icon: PackageSearch },
    ...(me?.role !== 'manager' || info?.demo_enabled ? [{ key: 'mine', label: '내 예약', icon: CalendarDays }] : []),
    ...(me?.role === 'manager' || info?.demo_enabled ? [{ key: 'operations', label: '운영 관리', icon: Settings2 }] : []),
  ] as { key: Page; label: string; icon: typeof PackageSearch }[];

  return (
    <div className="app-shell">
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
          {me ? <details className="role-menu" ref={roleMenu}>
            <summary><span className="avatar"><UserRound size={17} /></span><span className="role-label">{me.display_name}</span><ChevronDown size={15} /></summary>
            <div className="role-options">
              {info?.demo_enabled && <>
                <button type="button" onClick={() => void switchRole('student')} disabled={roleBusy}>학생으로 전환</button>
                <button type="button" onClick={() => void switchRole('manager')} disabled={roleBusy}>관리자로 전환</button>
                <button type="button" onClick={() => { setResetError(''); setResetDialog(true); }} disabled={roleBusy}><RotateCcw size={15} />데모 초기화</button>
              </>}
              <button type="button" onClick={() => void signOut()} disabled={roleBusy}><DoorOpen size={16} />로그아웃</button>
            </div>
          </details> : <button className="button secondary compact" disabled={!info} onClick={() => {
            pendingGear.current = null; loginTo('catalog');
          }}><UserRound size={17} />로그인</button>}
        </header>
        <main className="main-content" id="main-content">
          {notice && <div className="notice" role="status">
            <span>{notice}</span><button type="button" aria-label="안내 닫기" onClick={() => setNotice('')}>닫기</button>
          </div>}
          {page === 'catalog' ? <Catalog items={items} date={date} window={info?.window} setDate={(day) => {
            setItems(null); setDate(day);
          }} book={book} viewCalendar={setCalendar} error={problem} retry={retryCatalog} />
            : me && info && <Reservations key={me.id + ':' + page} user={me} dates={info.window} items={items} updateCatalog={refreshCatalog} notice={setNotice} browse={() => goto('catalog')} />}
        </main>
      </div>
      {signIn && <SignIn allowDemo={info?.demo_enabled ?? false} close={() => {
        setSignIn(false); pendingGear.current = null;
      }} onSuccess={onSignedIn} />}
      {calendar && info && <CalendarDialog equipment={calendar} initialDay={date} dates={info.window} close={() => setCalendar(null)} choose={book} />}
      {selection && info && <BookingDialog equipment={selection.item} initialDate={selection.day} initialStart={selection.start}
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
    </div>
  );
}
