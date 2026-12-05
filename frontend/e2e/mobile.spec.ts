import { devices, expect, test } from '@playwright/test';

test.use(devices['Pixel 7']);

test('shows one day on a phone and guides two students through a waiting offer', async ({ page }) => {
  await page.goto('./');
  await page.getByRole('button', { name: '대기열 체험', exact: true }).click();
  const intro = page.getByRole('dialog', { name: '대기열 체험' });
  await intro.getByRole('button', { name: '새 체험 시작' }).click();
  const calendar = page.getByRole('dialog', { name: '장비 주간 일정' });
  const day = calendar.getByRole('combobox', { name: '조회할 날짜' });
  await expect(day).toBeVisible();
  await expect(calendar.getByRole('table')).toBeHidden();
  const schedule = calendar.getByRole('list', { name: '선택한 날짜의 장비 일정' });
  await expect(schedule.getByRole('listitem')).toHaveCount(9);
  const cameraDay = await day.inputValue();
  const wait = schedule.getByRole('button', { name: /14:00 예약됨 · 대기 신청/ });
  await expect(wait).toBeVisible();
  await day.selectOption({ index: 1 });
  await expect(wait).toHaveCount(0);
  await day.selectOption(cameraDay);
  await wait.click();

  await page.getByRole('dialog', { name: '예약 대기 신청' })
    .getByRole('button', { name: '대기 신청', exact: true }).click();
  const guide = page.getByRole('region', { name: '대기열 체험 안내' });
  await guide.getByRole('button', { name: '학생 A 예약 열기' }).click();
  const reservation = page.getByRole('article', { name: '미러리스 카메라 예약' });
  await reservation.getByRole('button', { name: '예약 취소' }).click();
  await page.getByRole('dialog', { name: '예약 취소' }).getByRole('button', { name: '예약 취소' }).click();
  await guide.getByRole('button', { name: '학생 B 알림 열기' }).click();
  await page.getByRole('dialog', { name: '알림' }).getByRole('button', { name: /빈자리가 생겼어요/ }).click();
  await page.getByRole('article', { name: '미러리스 카메라 대기 신청' })
    .getByRole('button', { name: '예약 확정' }).click();
  await expect(guide.getByText('대기열 체험 완료')).toBeVisible();
  await expect(reservation.getByText('예약 완료', { exact: true })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
    await page.evaluate(() => window.innerWidth),
  );
});
