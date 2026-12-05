'use client';

import { CalendarDays, Camera, Laptop, LayoutGrid, MapPin, Search, Tablet, Wrench } from 'lucide-react';
import { useRef, useState } from 'react';
import { Category, Equipment, Session, categories, formatDay } from './client';

const filters = [
  ['all', '전체', LayoutGrid], ['laptop', '노트북', Laptop], ['tablet', '태블릿', Tablet],
  ['camera', '촬영 장비', Camera], ['accessory', '액세서리', Wrench],
] as const;

export function EquipmentPhoto({ image }: { image: Equipment['image'] }) {
  return <div className={'photo photo-' + image} aria-hidden="true"><span className="sprite" /></div>;
}

export function Catalog({ items, date, window, setDate, book, viewCalendar, guidedDemo, error, retry }: {
  items: Equipment[] | null; date: string; window: Session['window'] | undefined;
  setDate: (date: string) => void; book: (equipment: Equipment) => void; viewCalendar: (equipment: Equipment) => void;
  guidedDemo?: () => void;
  error: string; retry: () => void;
}) {
  const catalog = useRef<HTMLElement>(null);
  const [category, setCategory] = useState<Category | 'all'>('all');
  const [query, setQuery] = useState('');
  const filterText = query.trim().toLocaleLowerCase('ko');
  const shown = (items ?? []).filter((item) => (category === 'all' || item.category === category) &&
    [item.name, item.code, item.detail, categories[item.category]].some((value) => value.toLocaleLowerCase('ko').includes(filterText)));
  return (
    <>
      <section className="hero">
        <div className="hero-content">
          <h1>실습 장비를<br />예약하세요.</h1>
          <p>필요한 장비의 이용 가능 시간을 확인하고 예약하세요.</p>
          <div className="hero-actions">
            <button className="button hero-button" onClick={() => catalog.current?.scrollIntoView({ behavior: 'smooth' })}>장비 찾아보기</button>
            {guidedDemo && <button className="button hero-guide" onClick={guidedDemo}>대기열 체험</button>}
          </div>
        </div>
      </section>
      <section className="catalog" ref={catalog} aria-labelledby="catalog-title">
        <div className="catalog-heading">
          <div><h2 id="catalog-title">장비 목록</h2>
            <p>{date ? formatDay(date) : '예약 가능 날짜'} 기준{items ? ' · ' + items.filter((item) => item.available_slots > 0).length + '개 예약 가능' : ''}</p></div>
          <label className="date-picker"><CalendarDays size={17} /><span className="sr-only">장비 조회 날짜</span>
            <input type="date" value={date} min={window?.today} max={window?.last_date} disabled={!window} onChange={(event) => {
              if (event.target.value) setDate(event.target.value);
            }} />
          </label>
        </div>
        <div className="catalog-tools">
          <div className="filter-list" aria-label="장비 분류">
            {filters.map(([key, label, Icon]) => <button key={key} className="filter-button" aria-pressed={category === key} onClick={() => setCategory(key)}><Icon size={16} />{label}</button>)}
          </div>
          <label className="search"><Search size={17} /><span className="sr-only">장비 검색</span>
            <input type="search" value={query} placeholder="장비 이름 또는 코드 검색" onChange={(event) => setQuery(event.target.value)} />
          </label>
        </div>
        {error ? <div className="empty-state" role="alert"><p>{error}</p><button className="button secondary" onClick={retry}>다시 불러오기</button></div> : null}
        {!error && items === null && <div className="equipment-grid" aria-label="장비 목록을 불러오는 중" aria-busy="true">
          {[1, 2, 3].map((index) => <div key={index} className="skeleton" aria-hidden="true" />)}
        </div>}
        {!error && items !== null && shown.length === 0 && <div className="empty-state"><Search size={26} /><h3>표시할 장비가 없습니다.</h3><p>검색어나 장비 분류를 바꿔 보세요.</p></div>}
        {!error && shown.length > 0 && <div className="equipment-grid">
          {shown.map((item) => {
            const maintenance = item.state === 'maintenance';
            const available = item.available_slots > 0;
            const awaiting = item.awaiting_return_slots > 0;
            return (
              <article className="equipment-card" key={item.id}>
                <div className="card-media">
                  <EquipmentPhoto image={item.image} />
                  <span className={'status card-status ' + (maintenance || awaiting ? 'warning' : available ? 'good' : 'neutral')}>
                    <i />{maintenance ? '점검 중' : awaiting ? '반납 대기' : available ? '예약 가능' : '예약 마감'}
                  </span>
                </div>
                <div className="card-body">
                  <div className="card-meta"><span>{categories[item.category]}</span><span className="code">{item.code}</span></div>
                  <h3>{item.name}</h3><p>{item.detail}</p>
                  <div className="card-location"><MapPin size={15} /> {item.location}</div>
                  <div className="card-footer">
                    <span>{available ? item.available_slots + '개 시작 시간' : maintenance ? '정비 후 예약 가능' : awaiting ? '반납 후 예약 가능' : '가능 시간 없음'}</span>
                    <div className="card-actions">
                      <button className="button secondary" onClick={() => viewCalendar(item)} aria-label={item.name + ' 주간 일정'}>주간 일정</button>
                      <button className="button primary" disabled={!available} onClick={() => book(item)} aria-label={item.name + ' 예약하기'}>예약하기</button>
                    </div>
                  </div>
                </div>
              </article>
            );
          })}
        </div>}
      </section>
    </>
  );
}
