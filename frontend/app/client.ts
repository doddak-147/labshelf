export const HOUR = 3_600_000;
export type Role = 'student' | 'manager';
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
  available_slots: number;
  total_slots: number;
};
export type ReservationStatus = 'reserved' | 'checked_out' | 'returned' | 'cancelled';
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
};
export type ReservationEvent = { action: ReservationStatus; occurred_at: string; actor: string };
export type Action = 'cancel' | 'checkout' | 'return';

export const statusLabels: Record<ReservationStatus, string> = {
  reserved: '예약 완료', checked_out: '대여 중', returned: '반납 완료', cancelled: '취소됨',
};
export const actionLabels: Record<Action, string> = {
  cancel: '예약 취소', checkout: '인수 처리', return: '반납 처리',
};

export class ApiError extends Error {
  constructor(message: string, public readonly code?: string) {
    super(message);
  }
}

export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  let response: Response;
  try {
    response = await fetch('/api' + path, {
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
    const detail = body.detail;
    if (typeof detail?.message === 'string') throw new ApiError(detail.message, detail.code);
    if (Array.isArray(detail)) {
      const message = String(detail[0]?.msg ?? '').replace(/^Value error, /, '');
      throw new ApiError(/[가-힣]/.test(message) ? message : '입력한 값을 다시 확인하세요.');
    }
    throw new ApiError('요청을 완료할 수 없습니다. 잠시 후 다시 시도하세요.');
  }
  return body as T;
}

export const post = (body?: object): RequestInit => ({
  method: 'POST', ...(body ? { body: JSON.stringify(body) } : {}),
});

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
