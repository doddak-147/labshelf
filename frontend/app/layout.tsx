import type { Metadata } from 'next';
import type { ReactNode } from 'react';
import './styles.css';

export const metadata: Metadata = {
  title: 'LabShelf · 실습 장비 대여',
  description: '대학 실습 장비의 예약 가능 시간, 대여 내역과 반납 상태를 확인합니다.',
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return <html lang="ko"><body>{children}</body></html>;
}
