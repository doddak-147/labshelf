import { expect, test, type Page } from '@playwright/test';

const laptop = '경량 노트북 16″';

async function openCatalogue(page: Page) {
  await page.goto('/');
  await expect(page.getByRole('heading', { name: laptop })).toBeVisible();
}

async function reserveLaptop(page: Page) {
  await openCatalogue(page);
  await page.getByRole('button', { name: laptop + ' 주간 일정' }).click();
  const week = page.getByRole('dialog', { name: '장비 주간 일정' });
  await expect(week.getByRole('table')).toBeVisible();
  const slot = week.getByRole('button', { name: /예약 가능$/ }).first();
  const chosen = (await slot.getAttribute('aria-label'))?.match(/\d{2}:\d{2}/)?.[0];
  if (!chosen) throw new Error('Missing start time on the calendar slot');
  await slot.click();
  await page.getByRole('button', { name: '학생으로 체험' }).click();
  const booking = page.getByRole('dialog', { name: '장비 예약' });
  await expect(booking.getByRole('button', { name: chosen, exact: true })).toHaveAttribute('aria-pressed', 'true');
  await booking.getByRole('button', { name: '예약 확정' }).click();
  const row = page.getByRole('article', { name: laptop + ' 예약' });
  await expect(row.getByText('예약 완료', { exact: true })).toBeVisible();
  return row;
}

test('reserves a calendar slot and audits its cancellation', async ({ page }) => {
  const row = await reserveLaptop(page);
  await row.getByRole('button', { name: '예약 취소' }).click();
  await page.getByRole('dialog', { name: '예약 취소' }).getByRole('button', { name: '예약 취소' }).click();
  await expect(row.getByText('취소됨', { exact: true })).toBeVisible();
  await row.getByRole('button', { name: '이력' }).click();
  await expect(page.getByRole('dialog', { name: '예약 처리 이력' }).locator('.timeline li')).toHaveCount(2);
});

test('reassigns an overdue pickup then checks out and returns its substitute', async ({ page }) => {
  await openCatalogue(page);
  await page.getByRole('button', { name: '운영 관리', exact: true }).click();
  await page.getByRole('button', { name: '인수 보류', exact: true }).click();
  const delayed = page.getByRole('article', { name: '무선 마이크 세트 예약' });
  await expect(delayed.getByText('이전 이용자의 반납이 필요합니다.')).toBeVisible();
  await delayed.getByRole('button', { name: '대체 장비 배정' }).click();
  const replacement = page.getByRole('dialog', { name: '대체 장비 배정' });
  await replacement.getByLabel('대체 장비').selectOption({ label: '카메라 삼각대 · TR-001' });
  await replacement.getByRole('button', { name: '배정 확정' }).click();
  await page.getByRole('button', { name: '전체', exact: true }).click();
  const assigned = page.getByRole('article', { name: '카메라 삼각대 예약' });
  await assigned.getByRole('button', { name: '인수 처리' }).click();
  await page.getByRole('dialog', { name: '인수 처리' }).getByRole('button', { name: '인수 처리' }).click();
  await assigned.getByRole('button', { name: '반납 처리' }).click();
  await page.getByRole('dialog', { name: '반납 처리' }).getByRole('button', { name: '반납 처리' }).click();
  await expect(assigned.getByText('반납 완료', { exact: true })).toBeVisible();
  await assigned.getByRole('button', { name: '이력' }).click();
  await expect(page.getByRole('dialog', { name: '예약 처리 이력' }).getByText('대체 장비 배정')).toBeVisible();
});

test('keeps demo changes private across browsers and resets only the current workspace', async ({ page, browser, baseURL }) => {
  const row = await reserveLaptop(page);
  const other = await browser.newContext({ baseURL });
  try {
    const visitor = await other.newPage();
    await openCatalogue(visitor);
    await visitor.getByRole('button', { name: '운영 관리', exact: true }).click();
    await expect(visitor.getByRole('article', { name: '미러리스 카메라 예약' })).toBeVisible();
    await expect(visitor.getByRole('article', { name: laptop + ' 예약' })).toHaveCount(0);
    await expect(row).toBeVisible();
    await page.locator('.role-menu summary').click();
    await page.getByRole('button', { name: '데모 초기화' }).click();
    await page.getByRole('button', { name: '새 데모 시작' }).click();
    await expect(page.getByText('이 브라우저의 데모를 새로 시작했습니다.')).toBeVisible();
    await expect(page.getByRole('article', { name: '미러리스 카메라 예약' })).toBeVisible();
    await expect(row).toHaveCount(0);
    await expect(visitor.getByRole('article', { name: '미러리스 카메라 예약' })).toBeVisible();
  } finally {
    await other.close();
  }
});

test('schedules maintenance and shows it on the weekly calendar', async ({ page }) => {
  await openCatalogue(page);
  const day = await page.getByLabel('장비 조회 날짜').inputValue();
  const tomorrow = new Date(Date.parse(day + 'T12:00:00+09:00') + 86_400_000).toISOString().slice(0, 10);
  await page.getByRole('button', { name: '운영 관리', exact: true }).click();
  await page.getByRole('button', { name: '장비 관리', exact: true }).click();
  await page.getByRole('button', { name: laptop + ' 점검 일정' }).click();
  const maintenance = page.getByRole('dialog', { name: '장비 점검 일정' });
  await maintenance.getByLabel('점검 사유').fill('정기 점검 시연');
  await maintenance.getByLabel('시작 시각 (KST)').fill(tomorrow + 'T10:00');
  await maintenance.getByLabel('종료 시각 (KST)').fill(tomorrow + 'T11:00');
  await maintenance.getByRole('button', { name: '점검 일정 등록' }).click();
  await expect(maintenance.getByText('정기 점검 시연', { exact: true })).toBeVisible();
  await maintenance.getByRole('button', { name: '닫기' }).click();
  await page.getByRole('button', { name: '장비 찾기', exact: true }).click();
  await page.getByLabel('장비 조회 날짜').fill(tomorrow);
  await page.getByRole('button', { name: laptop + ' 주간 일정' }).click();
  await expect(page.getByRole('dialog', { name: '장비 주간 일정' })
    .locator('tbody tr').filter({ hasText: '10:00' }).getByText('점검 중', { exact: true })).toHaveCount(1);
});
