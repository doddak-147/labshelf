export const HOUR = 3_600_000;
export const BASE_PATH = process.env.NEXT_PUBLIC_LABSHELF_BASE_PATH ?? '';
export type Role = 'student' | 'manager';
export type DemoRole = Role | 'student_peer';
export type User = { id: number; display_name: string; role: Role };
export type Session = {
  user: User | null;
  demo_enabled: boolean;
  window: { today: string; suggested: string; last_date: string };
};
export type Category = 'laptop' | 'tablet' | 'camera' | 'accessory';
export const categories: Record<Category, string> = {
  laptop: '노트북', tablet: '태블릿', camera: '촬영 장비', accessory: '액세서리',
};
export type Equipment = {
  id: number;
  code: string;
  name: string;
  category: Category;
  detail: string;
  location: string;
  image: 'laptop' | 'tablet' | 'camera' | 'tripod' | 'microphone' | 'projector';
  state: 'ready' | 'maintenance';
  accessories: string[];
  available_slots: number;
  awaiting_return_slots: number;
  total_slots: number;
};
export type ReservationStatus = 'reserved' | 'checked_out' | 'returned' | 'cancelled' | 'no_show' | 'unfulfilled';
export type BlockReason = 'maintenance' | 'previous_loan';
export type Reservation = {
  id: number;
  equipment_id: number;
  equipment: string;
  code: string;
  image: Equipment['image'];
  location: string;
  borrower: string;
  status: ReservationStatus;
  starts_at: string;
  ends_at: string;
  overdue: boolean;
  can_checkout: boolean;
  expired: boolean;
  pickup_due_at: string;
  blocked_by: BlockReason | null;
};
export type Inspection = {
  condition: 'normal' | 'damaged';
  expected_accessories: string[];
  missing_accessories: string[];
  note: string | null;
};
export type ReservationEvent = {
  action: ReservationStatus | 'reassigned' | 'rescheduled';
  occurred_at: string; actor: string; note: string | null; inspection: Inspection | null;
};
export type Action = 'cancel' | 'checkout' | 'return';
export type SlotStatus = 'available' | 'reserved' | 'maintenance' | 'awaiting_return' | 'waitlist_hold' | 'closed';
export type CalendarDay = { date: string; slots: { starts_at: string; status: SlotStatus }[] };
export type AffectedBooking = Pick<Reservation, 'id' | 'borrower' | 'status' | 'starts_at' | 'ends_at'>;
export type MaintenanceWindow = {
  id: number; starts_at: string; ends_at: string; reason: string;
  cancelled_at: string | null; finished: boolean; affected: AffectedBooking[];
};
export type WaitlistEntry = {
  id: number; equipment: string; starts_at: string; ends_at: string;
  status: 'waiting' | 'offered' | 'claimed' | 'cancelled' | 'expired';
  offer_until: string | null; reservation_id: number | null;
};
export type Notification = {
  id: number; kind: 'waitlist_offer' | 'pickup_reminder' | 'maintenance_hold';
  equipment_name: string; starts_at: string; created_at: string; read_at: string | null;
  waitlist_id: number | null; reservation_id: number | null;
};

export const statusLabels: Record<ReservationEvent['action'], string> = {
  reserved: '예약 완료', checked_out: '대여 중', returned: '반납 완료', cancelled: '취소됨',
  no_show: '미수령', unfulfilled: '장비실 사유로 종료', reassigned: '대체 장비 배정', rescheduled: '예약 시간 변경',
};
export const blockLabels: Record<BlockReason, string> = {
  maintenance: '예약 시간과 장비 점검이 겹칩니다.',
  previous_loan: '이전 이용자의 반납이 필요합니다.',
};
export const actionLabels: Record<Action, string> = {
  cancel: '예약 취소', checkout: '인수 처리', return: '반납 처리',
};

export class ApiError extends Error {
  constructor(message: string, public readonly code?: string, public readonly status?: number) {
    super(message);
  }
}

export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  let response: Response;
  try {
    response = await fetch(BASE_PATH + '/api' + path, {
      cache: 'no-store',
      ...options,
      headers: {
        ...(options.body ? { 'Content-Type': 'application/json' } : {}),
        ...options.headers,
      },
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error;
    throw new ApiError('서버에 연결할 수 없습니다. 잠시 후 다시 시도하세요.');
  }
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = body?.detail;
    if (typeof detail?.message === 'string') throw new ApiError(detail.message, detail.code, response.status);
    if (Array.isArray(detail)) {
      const message = String(detail[0]?.msg ?? '').replace(/^Value error, /, '');
      throw new ApiError(/[가-힣]/.test(message) ? message : '입력한 값을 다시 확인하세요.', undefined, response.status);
    }
    throw new ApiError('요청을 완료할 수 없습니다. 잠시 후 다시 시도하세요.', undefined, response.status);
  }
  return body as T;
}

export const post = (body?: object): RequestInit => ({
  method: 'POST', ...(body ? { body: JSON.stringify(body) } : {}),
});

export const parseAccessories = (value: string) => [...new Set(value.split(/[,\n]/).map((part) => part.trim()).filter(Boolean))];

export const messageFor = (error: unknown) => error instanceof ApiError
  ? error.message : '문제가 발생했습니다. 다시 시도하세요.';

const dateFormatter = new Intl.DateTimeFormat('ko-KR', {
  timeZone: 'Asia/Seoul', month: 'long', day: 'numeric', weekday: 'short',
});
const timeFormatter = new Intl.DateTimeFormat('en-GB', {
  timeZone: 'Asia/Seoul', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
});
export const formatDay = (value: string) => dateFormatter.format(new Date(value.length === 10 ? value + 'T12:00:00+09:00' : value));
export const formatTime = (value: string | number) => timeFormatter.format(new Date(value));
export const dateKey = (value: string) => new Intl.DateTimeFormat('sv-SE', {
  timeZone: 'Asia/Seoul', year: 'numeric', month: '2-digit', day: '2-digit',
}).format(new Date(value));
export function addDays(day: string, count: number) {
  return new Date(Date.parse(day + 'T12:00:00+09:00') + count * 24 * HOUR).toISOString().slice(0, 10);
}
