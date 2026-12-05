import { expect, test, type Page } from '@playwright/test';

const laptop = '경량 노트북 16″';
const camera = '미러리스 카메라';

async function openCatalogue(page: Page) {
  await page.goto('./');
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
  const checkout = page.getByRole('dialog', { name: '인수 처리' });
  await expect(checkout.getByRole('checkbox', { name: '퀵 릴리즈 플레이트' })).toBeEnabled();
  await checkout.getByRole('button', { name: '인수 처리' }).click();
  await assigned.getByRole('button', { name: '반납 처리' }).click();
  const returned = page.getByRole('dialog', { name: '반납 처리' });
  await returned.getByRole('checkbox', { name: '퀵 릴리즈 플레이트' }).check();
  await returned.getByLabel('장비 상태').selectOption('damaged');
  await returned.getByLabel('관리자 메모 (선택)').fill('플레이트 분실과 다리 파손 확인');
  await returned.getByRole('checkbox', { name: '반납 후 바로 점검 등록' }).check();
  await returned.getByRole('button', { name: '반납 처리' }).click();
  await expect(assigned.getByText('반납 완료', { exact: true })).toBeVisible();
  await expect(page.getByText('점검 등록, 영향받는 예약 0건')).toBeVisible();
  await assigned.getByRole('button', { name: '이력' }).click();
  const history = page.getByRole('dialog', { name: '예약 처리 이력' });
  await expect(history.getByText('대체 장비 배정')).toBeVisible();
  await expect(history.getByText('누락 퀵 릴리즈 플레이트')).toBeVisible();
  await expect(history.getByText('플레이트 분실과 다리 파손 확인')).toBeVisible();
});

test('moves a booking to a new time under the same ID and shows the audit history', async ({ page }) => {
  const created = page.waitForResponse((response) =>
    response.url().endsWith('/api/reservations') && response.request().method() === 'POST' && response.status() === 201,
  );
  const row = await reserveLaptop(page);
  const receipt = await (await created).json();
  await row.getByRole('button', { name: '시간 변경' }).click();
  const change = page.getByRole('dialog', { name: '예약 시간 변경' });
  const oldDay = await change.getByLabel('이용 날짜').inputValue();
  const later = new Date(Date.parse(oldDay + 'T12:00:00+09:00') + 86_400_000).toISOString().slice(0, 10);
  await change.getByLabel('이용 날짜').fill(later);
  await change.getByRole('button', { name: '09:00', exact: true }).click();
  const updated = page.waitForResponse((response) =>
    response.url().endsWith('/api/reservations/' + receipt.id + '/schedule') && response.request().method() === 'PATCH',
  );
  await change.getByRole('button', { name: '변경 확정' }).click();
  expect(await (await updated).json()).toEqual({ id: receipt.id, status: 'reserved' });
  await expect(page.getByText('예약 시간을 변경했습니다.')).toBeVisible();
  await expect(row.getByText('09:00–10:00')).toBeVisible();
  await row.getByRole('button', { name: '이력' }).click();
  await expect(page.getByRole('dialog', { name: '예약 처리 이력' }).getByText('예약 시간 변경')).toBeVisible();
});

test('recovers the same booking when the committed response is lost', async ({ page }) => {
  const keys: string[] = [];
  const ids: number[] = [];
  await page.route('**/api/reservations', async (route) => {
    if (route.request().method() !== 'POST') {
      await route.continue();
      return;
    }
    keys.push(route.request().headers()['idempotency-key']);
    const response = await route.fetch();
    expect(response.status()).toBe(201);
    ids.push((await response.json()).id);
    if (ids.length === 1) await route.abort('failed');
    else await route.fulfill({ response });
  });
  await openCatalogue(page);
  await page.getByRole('button', { name: laptop + ' 예약하기' }).click();
  await page.getByRole('button', { name: '학생으로 체험' }).click();
  const booking = page.getByRole('dialog', { name: '장비 예약' });
  await booking.locator('.slot').first().click();
  await booking.getByRole('button', { name: '예약 확정' }).click();
  await expect(booking.getByRole('alert')).toContainText('응답을 받지 못했습니다.');
  await booking.getByRole('button', { name: '예약 결과 다시 확인' }).click();
  const row = page.getByRole('article', { name: laptop + ' 예약' });
  await expect(row).toHaveCount(1);
  expect(keys).toEqual([expect.any(String), keys[0]]);
  expect(ids).toEqual([expect.any(Number), ids[0]]);
  await row.getByRole('button', { name: '이력' }).click();
  await expect(page.getByRole('dialog', { name: '예약 처리 이력' }).locator('.timeline li')).toHaveCount(1);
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

test('offers a cancelled slot to a waiting student who opens the alert and confirms', async ({ page }) => {
  const roleMenu = page.locator('.role-menu summary');
  await openCatalogue(page);
  await page.getByRole('button', { name: '로그인', exact: true }).click();
  await page.getByRole('button', { name: '학생으로 체험' }).click();
  await roleMenu.click();
  await page.getByRole('button', { name: '다른 학생으로 전환' }).click();
  await expect(roleMenu).toContainText('다른 실습실 학생');
  await page.getByRole('button', { name: camera + ' 주간 일정' }).click();
  const week = page.getByRole('dialog', { name: '장비 주간 일정' });
  await week.getByRole('button', { name: /14:00 예약됨 · 대기 신청/ }).click();
  await page.getByRole('dialog', { name: '예약 대기 신청' }).getByRole('button', { name: '대기 신청', exact: true }).click();
  await expect(page.getByRole('article', { name: camera + ' 대기 신청' }).getByText('대기 중')).toBeVisible();

  await roleMenu.click();
  await page.getByRole('button', { name: '학생으로 전환', exact: true }).click();
  await page.getByRole('button', { name: '내 예약', exact: true }).click();
  const original = page.getByRole('article', { name: camera + ' 예약' });
  await original.getByRole('button', { name: '예약 취소' }).click();
  await page.getByRole('dialog', { name: '예약 취소' }).getByRole('button', { name: '예약 취소' }).click();
  await expect(original.getByText('취소됨')).toBeVisible();
  await expect(page.getByRole('button', { name: '알림', exact: true })).toBeVisible();

  await roleMenu.click();
  await page.getByRole('button', { name: '다른 학생으로 전환' }).click();
  await page.getByRole('button', { name: '알림 1개 읽지 않음' }).click();
  const alert = page.getByRole('dialog', { name: '알림' });
  await alert.getByRole('button', { name: /빈자리가 생겼어요/ }).click();
  const offer = page.getByRole('article', { name: camera + ' 대기 신청' });
  await expect(offer.getByText('예약 제안')).toBeVisible();
  await offer.getByRole('button', { name: '예약 확정' }).click();
  await expect(page.getByRole('article', { name: camera + ' 예약' }).getByText('예약 완료', { exact: true })).toBeVisible();
});

test('shows the live automation heartbeat to the manager', async ({ page, baseURL }) => {
  const health = await page.request.get(new URL('./api/health/automation', baseURL).toString());
  expect(health.status()).toBe(200);
  expect(await health.json()).toMatchObject({ status: 'ok', last_success_at: expect.any(String) });
  await openCatalogue(page);
  await page.getByRole('button', { name: '운영 관리', exact: true }).click();
  const panel = page.getByRole('region', { name: '자동 처리 상태' });
  await expect(panel.getByText('정상', { exact: true })).toBeVisible();
  await expect(panel.locator('time')).toHaveAttribute('datetime', /T.*(?:Z|\+00:00)$/);
});
