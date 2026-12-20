<?php

namespace App\UseCases\Booking;

use App\ApiClients\ExternalCalendarClient;
use App\Mail\AppointmentDeletedMail;
use App\Models\Appointment;
use App\Models\Service;
use App\Models\Setting;
use App\Models\User;
use App\Models\Webhook;
use Illuminate\Support\Facades\Cache;
use Illuminate\Support\Facades\Http;
use Illuminate\Support\Facades\Log;
use Illuminate\Support\Facades\Mail;
use RuntimeException;
use Throwable;

/**
 * 予約の取り消し（legacy の Booking_cancellation::of の、入力の検査を通ったあとの部分）。
 * 回数制限、ハッシュの予約の削除、外部カレンダーの同期、通知メール、webhook（appointment_delete）。
 */
class BookingCancellation
{
    /** 同じ IP の取り消しを数える回数（保存済みの回数がこれ以上なら止める。6 回目から） */
    private const int MAX_ATTEMPTS = 5;

    /**
     * 回数の記録の寿命（秒）。legacy は CI3 の file キャッシュに 600 秒で保存し、保存から 600 秒ちょうどはまだ有効で
     * 601 秒目に消える（Cache_file::_get の time() > time + ttl）。Laravel のキャッシュは期限の秒で消えるので 601。
     */
    private const int ATTEMPTS_TTL = 601;

    public function __construct(private readonly ExternalCalendarClient $calendars) {}

    /**
     * 取り消しの回数を数え、多すぎれば例外にする（Booking_cancellation.php:175-200）。
     * 記録がない最初の回は 1 を保存する。2 回目からは保存済みの回数 + 1 を保存し直し（寿命も延びる）、
     * 保存済みの回数が 5 以上なら止める。
     */
    public function applyRateLimit(string $ip): void
    {
        $key = 'cancellation_attempts_'.str_replace([':', '.'], '_', $ip);
        $attempts = Cache::get($key);

        if ($attempts === null) {
            Cache::put($key, 1, self::ATTEMPTS_TTL);

            return;
        }

        Cache::put($key, (int) $attempts + 1, self::ATTEMPTS_TTL);

        if ((int) $attempts >= self::MAX_ATTEMPTS) {
            Log::error('Cancellation rate limit exceeded for IP: '.$ip);

            throw new RuntimeException('Too many cancellation attempts. Please try again later.');
        }
    }

    /**
     * ハッシュの予約を取り消す。予約がなければ false。
     * ハッシュは legacy（MariaDB の照合順序）と同じく大文字小文字を区別せずに探す。
     */
    public function cancel(string $hash, string $reason): bool
    {
        $appointment = Appointment::query()
            ->where('is_unavailability', false)
            ->whereRaw('LOWER(hash) = LOWER(?)', [$hash])
            ->orderBy('id')
            ->first();

        if ($appointment === null) {
            return false;
        }

        // legacy の find と同じく、提供者、顧客、サービスが見つからなければ削除の前に例外にする
        $provider = User::query()->with('userSettings')->where('role', 'provider')->find($appointment->provider_id)
            ?? throw new RuntimeException('The record with the provided id was not found in the database: '.$appointment->provider_id);
        $customer = User::query()->where('role', 'customer')->find($appointment->customer_id)
            ?? throw new RuntimeException('The record with the provided id was not found in the database: '.$appointment->customer_id);
        $service = Service::query()->find($appointment->service_id)
            ?? throw new RuntimeException('The record with the provided id was not found in the database: '.$appointment->service_id);

        $payload = $this->legacyPayload($appointment);

        $appointment->delete();

        $this->syncDeleted($appointment, $provider);
        $this->notifyDeleted($appointment, $service, $provider, $customer, $reason);
        $this->triggerWebhooks('appointment_delete', $payload);

        return true;
    }

    /**
     * Google と CalDAV の予定を消す。失敗は記録して続ける（legacy の Synchronization::sync_appointment_deleted）。
     */
    private function syncDeleted(Appointment $appointment, User $provider): void
    {
        $settings = $provider->userSettings;

        if ($settings?->google_sync && ! empty($appointment->id_google_calendar)) {
            try {
                $this->calendars->deleteGoogleEvent($settings, (string) $appointment->id_google_calendar);
            } catch (Throwable $e) {
                report($e);
            }
        }

        if ($settings?->caldav_sync && ! empty($appointment->id_caldav_calendar)) {
            try {
                $this->calendars->deleteCaldavEvent($settings, (string) $appointment->id_caldav_calendar);
            } catch (Throwable $e) {
                report($e);
            }
        }
    }

    /**
     * 提供者、顧客、管理者、担当の秘書へ取り消しのメールを送る。1 通の失敗は記録して次へ進む
     * （legacy の Notifications::notify_appointment_deleted）。
     */
    private function notifyDeleted(Appointment $appointment, Service $service, User $provider, User $customer, string $reason): void
    {
        $recipients = [];

        // 提供者は通知の設定が真のときだけ
        if ($provider->userSettings?->notifications === true) {
            $recipients[] = $provider;
        }

        if (! empty($customer->email) && filter_var($this->setting('customer_notifications'), FILTER_VALIDATE_BOOLEAN)) {
            $recipients[] = $customer;
        }

        // 管理者と秘書は通知を切っているときだけ外す（legacy の === '0'）
        $admins = User::query()->with('userSettings')->where('role', 'admin')->orderBy('id')->get();
        foreach ($admins as $admin) {
            if ($admin->userSettings?->notifications !== false) {
                $recipients[] = $admin;
            }
        }

        $secretaries = User::query()->with(['userSettings', 'managedProviders'])->where('role', 'secretary')->orderBy('id')->get();
        foreach ($secretaries as $secretary) {
            if ($secretary->userSettings?->notifications !== false
                && $secretary->managedProviders->contains('id', $provider->id)) {
                $recipients[] = $secretary;
            }
        }

        foreach ($recipients as $recipient) {
            try {
                Mail::to((string) $recipient->email)->send(new AppointmentDeletedMail(
                    $appointment,
                    $service,
                    $provider,
                    $customer,
                    $this->mailSettings(),
                    $reason,
                    $recipient->timezone,
                ));
            } catch (Throwable $e) {
                report($e);
            }
        }
    }

    /**
     * 登録された webhook のうち、この操作を持つものへ POST する。1 件の失敗は記録して次へ進む
     * （legacy の Webhooks_client::trigger）。
     *
     * @param  array<string, mixed>  $payload
     */
    private function triggerWebhooks(string $action, array $payload): void
    {
        foreach (Webhook::query()->orderBy('id')->get() as $webhook) {
            $actions = array_filter(array_map('trim', explode(',', (string) $webhook->actions)));

            if (! in_array($action, $actions, true)) {
                continue;
            }

            $headers = [];
            if (! empty($webhook->secret_header) && ! empty($webhook->secret_token)) {
                $headers[(string) $webhook->secret_header] = (string) $webhook->secret_token;
            }

            try {
                Http::withHeaders($headers)
                    ->withOptions(['verify' => (bool) $webhook->is_ssl_verified])
                    ->post((string) $webhook->url, ['action' => $action, 'payload' => $payload])
                    ->throw();
            } catch (Throwable $e) {
                report($e);
            }
        }
    }

    /**
     * webhook に送る予約（legacy の appointments の行と同じ列名。数値と真偽は legacy の cast と同じ型）。
     *
     * @return array<string, mixed>
     */
    private function legacyPayload(Appointment $appointment): array
    {
        return [
            'id' => (int) $appointment->id,
            'book_datetime' => $appointment->book_datetime,
            'start_datetime' => $appointment->start_datetime,
            'end_datetime' => $appointment->end_datetime,
            'location' => $appointment->location,
            'meeting_link' => $appointment->meeting_link,
            'notes' => $appointment->notes,
            'hash' => $appointment->hash,
            'color' => $appointment->color,
            'status' => $appointment->status,
            'is_unavailability' => (bool) $appointment->is_unavailability,
            'id_users_provider' => $appointment->provider_id,
            'id_users_customer' => $appointment->customer_id,
            'id_services' => $appointment->service_id,
            'id_google_calendar' => $appointment->id_google_calendar,
            'id_caldav_calendar' => $appointment->id_caldav_calendar,
        ];
    }

    /**
     * メールに載せる会社の設定（legacy の of の $settings）。既定の色なら色を付けない。
     *
     * @return array<string, string|null>
     */
    private function mailSettings(): array
    {
        $color = $this->setting('company_color');

        return [
            'company_name' => $this->setting('company_name'),
            'company_email' => $this->setting('company_email'),
            'company_link' => $this->setting('company_link'),
            'company_color' => ! empty($color) && $color !== '#ffffff' ? $color : null,
            'date_format' => $this->setting('date_format'),
            'time_format' => $this->setting('time_format'),
        ];
    }

    private function setting(string $name): ?string
    {
        $value = Setting::query()->where('name', $name)->value('value');

        return $value === null ? null : (string) $value;
    }
}
