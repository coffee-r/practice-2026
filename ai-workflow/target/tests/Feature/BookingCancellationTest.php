<?php

namespace Tests\Feature;

use App\Mail\AppointmentDeletedMail;
use App\Models\Appointment;
use App\Models\Service;
use App\Models\Setting;
use App\Models\User;
use App\Models\UserSetting;
use App\Models\Webhook;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Http\Client\Request as HttpRequest;
use Illuminate\Support\Facades\Hash;
use Illuminate\Support\Facades\Http;
use Illuminate\Support\Facades\Mail;
use Tests\TestCase;

/**
 * 予約の取り消し（legacy の Booking_cancellation::of）。ゴールデンでは 200 の画面のステータスしか見ないので、
 * どの画面を出すか、削除、メール、同期、webhook、回数制限の境界をここで確かめる。
 */
class BookingCancellationTest extends TestCase
{
    use RefreshDatabase;

    private const string NOT_FOUND = 'Appointment Not Found';

    private const string UNEXPECTED = 'Unexpected Issues';

    private const string CANCELLED = 'Your appointment has been successfully cancelled.';

    private int $seq = 0;

    private User $provider;

    private User $customer;

    private Service $service;

    protected function setUp(): void
    {
        parent::setUp();

        $this->freezeClock();
        Mail::fake();
        Http::preventStrayRequests();

        Setting::query()->insert([
            ['name' => 'disable_booking', 'value' => '0'],
            ['name' => 'customer_notifications', 'value' => '1'],
            ['name' => 'company_name', 'value' => 'Acme'],
            ['name' => 'company_email', 'value' => 'info@acme.example'],
            ['name' => 'company_link', 'value' => 'https://acme.example'],
            ['name' => 'company_color', 'value' => '#ffffff'],
        ]);
        $this->service = Service::query()->create(['name' => 'Session', 'duration' => 30, 'slot_interval' => 30, 'attendants_number' => 1]);
        $this->provider = $this->makeUser('provider', ['notifications' => true]);
        $this->customer = $this->makeUser('customer', null, 'Asia/Tokyo');
    }

    /**
     * @param  array<string, mixed>|null  $settings
     */
    private function makeUser(string $role, ?array $settings, string $timezone = 'UTC'): User
    {
        $n = ++$this->seq;
        $user = User::query()->create([
            'name' => "{$role}{$n}", 'first_name' => ucfirst($role), 'last_name' => (string) $n,
            'email' => "{$role}{$n}@example.org", 'timezone' => $timezone,
            'password' => Hash::make('secret123'), 'role' => $role,
        ]);
        if ($settings !== null) {
            UserSetting::query()->create(['user_id' => $user->id, 'username' => "{$role}{$n}"] + $settings);
        }

        return $user;
    }

    /**
     * @param  array<string, mixed>  $attrs
     */
    private function makeAppointment(string $hash, array $attrs = []): Appointment
    {
        return Appointment::query()->create($attrs + [
            'book_datetime' => '2026-12-19 12:00:00',
            'start_datetime' => '2027-02-15 10:00:00',
            'end_datetime' => '2027-02-15 10:30:00',
            'hash' => $hash,
            'color' => '#7cbae8',
            'status' => '',
            'is_unavailability' => false,
            'provider_id' => $this->provider->id,
            'customer_id' => $this->customer->id,
            'service_id' => $this->service->id,
        ]);
    }

    private function cancel(string $hash, mixed $reason = 'sick'): \Illuminate\Testing\TestResponse
    {
        return $this->postJson("/booking_cancellation/of/{$hash}", ['cancellation_reason' => $reason]);
    }

    public function test_booking_disabled_is_forbidden_before_the_hash_format_check(): void
    {
        Setting::query()->where('name', 'disable_booking')->update(['value' => '1']);
        $appointment = $this->makeAppointment('Hash0001');

        $this->getJson('/booking_cancellation/of/bad-hash')->assertStatus(403)->assertJson(['message' => 'Forbidden']);
        $this->cancel('Hash0001')->assertStatus(403);
        $this->assertModelExists($appointment);
    }

    public function test_invalid_hash_format_is_400_even_for_get(): void
    {
        $this->getJson('/booking_cancellation/of/bad-hash')->assertStatus(400)
            ->assertJson(['message' => 'Invalid appointment hash format.']);
        $this->cancel('bad_hash')->assertStatus(400);
    }

    public function test_methods_other_than_post_are_forbidden(): void
    {
        $appointment = $this->makeAppointment('Hash0001');

        $this->getJson('/booking_cancellation/of/Hash0001?cancellation_reason=sick')->assertStatus(403)->assertJson(['message' => 'Forbidden']);
        $this->putJson('/booking_cancellation/of/Hash0001', ['cancellation_reason' => 'sick'])->assertStatus(403);
        $this->assertModelExists($appointment);
    }

    public function test_missing_hash_has_no_route(): void
    {
        $this->postJson('/booking_cancellation/of', ['cancellation_reason' => 'sick'])->assertStatus(404);
    }

    public function test_reason_that_fails_the_check_shows_the_unexpected_issues_page(): void
    {
        $appointment = $this->makeAppointment('Hash0001');

        $this->postJson('/booking_cancellation/of/Hash0001', [])->assertOk()->assertSee(self::UNEXPECTED);
        $this->cancel('Hash0001', '')->assertOk()->assertSee(self::UNEXPECTED);
        $this->cancel('Hash0001', 123)->assertOk()->assertSee(self::UNEXPECTED);
        $this->cancel('Hash0001', ['sick'])->assertOk()->assertSee(self::UNEXPECTED);

        $this->assertModelExists($appointment);
        Mail::assertNothingSent();
    }

    public function test_zero_and_whitespace_reasons_are_forbidden_and_not_counted(): void
    {
        $appointment = $this->makeAppointment('Hash0001');

        $this->cancel('Hash0001', '0')->assertStatus(403);
        // DIV-S20-02: legacy は空白だけを通すが、空の理由と同じ 403 にする
        foreach (range(1, 6) as $_) {
            $this->cancel('Hash0001', '   ')->assertStatus(403);
        }
        $this->post('/booking_cancellation/of/Hash0001', ['cancellation_reason' => " \t "])->assertStatus(403);
        $this->assertModelExists($appointment);

        // 403 は回数制限に数えないので、続く取り消しは通る
        $this->cancel('Hash0001')->assertOk()->assertSee(self::CANCELLED);
    }

    public function test_unknown_hash_shows_the_not_found_page(): void
    {
        $this->makeAppointment('Hash0001');

        $this->cancel('Unknown0000')->assertOk()->assertSee(self::NOT_FOUND)->assertDontSee(self::CANCELLED);
        $this->cancel('Hash000')->assertOk()->assertSee(self::NOT_FOUND);
        Mail::assertNothingSent();
    }

    public function test_unavailability_hash_is_not_found(): void
    {
        $unavailability = $this->makeAppointment('Unavail0001', ['is_unavailability' => true]);

        $this->cancel('Unavail0001')->assertOk()->assertSee(self::NOT_FOUND);
        $this->assertModelExists($unavailability);
    }

    public function test_cancel_deletes_the_appointment_with_a_case_insensitive_hash(): void
    {
        $appointment = $this->makeAppointment('HashD0004');
        $other = $this->makeAppointment('HashB0002');

        $this->cancel('hashd0004')->assertOk()->assertSee(self::CANCELLED);

        $this->assertModelMissing($appointment);
        $this->assertModelExists($other);
    }

    public function test_cancel_by_form_post(): void
    {
        $appointment = $this->makeAppointment('Hash0001');

        $this->post('/booking_cancellation/of/Hash0001', ['cancellation_reason' => 'sick'])->assertOk()->assertSee(self::CANCELLED);
        $this->assertModelMissing($appointment);
    }

    public function test_cancel_emails_the_provider_customer_admins_and_managing_secretaries(): void
    {
        $adminOn = $this->makeUser('admin', ['notifications' => true]);
        $adminDefault = $this->makeUser('admin', null);
        $adminOff = $this->makeUser('admin', ['notifications' => false]);
        $secretary = $this->makeUser('secretary', ['notifications' => true]);
        $secretary->managedProviders()->attach($this->provider->id);
        $otherSecretary = $this->makeUser('secretary', ['notifications' => true]);
        $mutedSecretary = $this->makeUser('secretary', ['notifications' => false]);
        $mutedSecretary->managedProviders()->attach($this->provider->id);
        $this->makeAppointment('Hash0001');

        $this->cancel('Hash0001', '  <b>Sick</b> day  ')->assertOk();

        $to = [];
        Mail::assertSent(AppointmentDeletedMail::class, function (AppointmentDeletedMail $mail) use (&$to): bool {
            $to[] = $mail->to[0]['address'];
            $this->assertSame('Sick day', $mail->reason);
            $this->assertNull($mail->settings['company_color']); // 既定の色（#ffffff）は付けない
            $this->assertSame('Acme', $mail->settings['company_name']);

            return true;
        });
        $this->assertEqualsCanonicalizing(
            [$this->provider->email, $this->customer->email, $adminOn->email, $adminDefault->email, $secretary->email],
            $to,
        );
        $this->assertNotContains($adminOff->email, $to);
        $this->assertNotContains($otherSecretary->email, $to);
    }

    public function test_provider_with_notifications_off_and_customer_notifications_off_get_no_email(): void
    {
        UserSetting::query()->where('user_id', $this->provider->id)->update(['notifications' => false]);
        Setting::query()->where('name', 'customer_notifications')->update(['value' => '0']);
        $this->makeAppointment('Hash0001');

        $this->cancel('Hash0001')->assertOk()->assertSee(self::CANCELLED);
        Mail::assertNothingSent();
    }

    public function test_email_times_are_shown_in_the_recipient_timezone(): void
    {
        $this->makeAppointment('Hash0001');

        $this->cancel('Hash0001')->assertOk();

        Mail::assertSent(AppointmentDeletedMail::class, fn (AppointmentDeletedMail $m) => $m->hasTo($this->customer->email)
            && $m->start === '2027-02-15 19:00:00' && $m->end === '2027-02-15 19:30:00');
        Mail::assertSent(AppointmentDeletedMail::class, fn (AppointmentDeletedMail $m) => $m->hasTo($this->provider->email)
            && $m->start === '2027-02-15 10:00:00' && $m->hasFrom('info@acme.example') && $m->hasSubject('Appointment Cancelled'));
    }

    public function test_reason_is_cut_to_1000_bytes(): void
    {
        $this->makeAppointment('Hash0001');

        $this->cancel('Hash0001', str_repeat('a', 1200))->assertOk();

        Mail::assertSent(AppointmentDeletedMail::class, fn (AppointmentDeletedMail $m) => strlen($m->reason) === 1000);
    }

    public function test_cancel_triggers_the_appointment_delete_webhooks(): void
    {
        Webhook::query()->create(['name' => 'del', 'url' => 'https://hooks.example/del', 'actions' => 'appointment_save, appointment_delete',
            'secret_header' => 'X-Secret', 'secret_token' => 'tok', 'is_ssl_verified' => true]);
        Webhook::query()->create(['name' => 'save', 'url' => 'https://hooks.example/save', 'actions' => 'appointment_save', 'is_ssl_verified' => true]);
        Http::fake();
        $appointment = $this->makeAppointment('Hash0001');

        $this->cancel('Hash0001')->assertOk()->assertSee(self::CANCELLED);

        Http::assertSentCount(1);
        Http::assertSent(fn (HttpRequest $r) => $r->url() === 'https://hooks.example/del'
            && $r->method() === 'POST'
            && $r->hasHeader('X-Secret', 'tok')
            && $r['action'] === 'appointment_delete'
            && $r['payload']['id'] === $appointment->id
            && $r['payload']['hash'] === 'Hash0001'
            && $r['payload']['id_users_provider'] === $this->provider->id
            && $r['payload']['id_users_customer'] === $this->customer->id
            && $r['payload']['id_services'] === $this->service->id
            && $r['payload']['is_unavailability'] === false);
    }

    public function test_webhook_failure_does_not_stop_the_cancellation(): void
    {
        Webhook::query()->create(['name' => 'del', 'url' => 'https://hooks.example/del', 'actions' => 'appointment_delete', 'is_ssl_verified' => false]);
        Http::fake(['hooks.example/*' => Http::response('', 500)]);
        $appointment = $this->makeAppointment('Hash0001');

        $this->cancel('Hash0001')->assertOk()->assertSee(self::CANCELLED);
        $this->assertModelMissing($appointment);
    }

    public function test_cancel_deletes_the_google_event(): void
    {
        config(['services.google.client_id' => 'cid', 'services.google.client_secret' => 'csecret']);
        UserSetting::query()->where('user_id', $this->provider->id)->update([
            'google_sync' => true, 'google_calendar' => 'cal@example.org', 'google_token' => json_encode(['refresh_token' => 'rtok']),
        ]);
        Http::fake([
            'oauth2.googleapis.com/*' => Http::response(['access_token' => 'atok']),
            'www.googleapis.com/*' => Http::response('', 204),
        ]);
        $this->makeAppointment('Hash0001', ['id_google_calendar' => 'gev1']);

        $this->cancel('Hash0001')->assertOk()->assertSee(self::CANCELLED);

        Http::assertSent(fn (HttpRequest $r) => $r->url() === 'https://oauth2.googleapis.com/token'
            && $r['refresh_token'] === 'rtok' && $r['grant_type'] === 'refresh_token' && $r['client_id'] === 'cid');
        Http::assertSent(fn (HttpRequest $r) => $r->method() === 'DELETE'
            && $r->url() === 'https://www.googleapis.com/calendar/v3/calendars/cal%40example.org/events/gev1'
            && $r->hasHeader('Authorization', 'Bearer atok'));
    }

    public function test_google_sync_without_refresh_token_is_skipped_and_cancels(): void
    {
        UserSetting::query()->where('user_id', $this->provider->id)->update(['google_sync' => true, 'google_token' => '{}']);
        Http::fake();
        $appointment = $this->makeAppointment('Hash0001', ['id_google_calendar' => 'gev1']);

        $this->cancel('Hash0001')->assertOk()->assertSee(self::CANCELLED);
        Http::assertNothingSent();
        $this->assertModelMissing($appointment);
    }

    public function test_no_sync_when_the_appointment_has_no_calendar_ids(): void
    {
        UserSetting::query()->where('user_id', $this->provider->id)->update([
            'google_sync' => true, 'google_token' => json_encode(['refresh_token' => 'rtok']),
            'caldav_sync' => true, 'caldav_url' => 'https://93.184.216.34/cal/',
        ]);
        Http::fake();
        $this->makeAppointment('Hash0001');

        $this->cancel('Hash0001')->assertOk();
        Http::assertNothingSent();
    }

    public function test_cancel_deletes_the_caldav_event(): void
    {
        UserSetting::query()->where('user_id', $this->provider->id)->update([
            'caldav_sync' => true, 'caldav_url' => 'https://93.184.216.34/cal/', 'caldav_username' => 'u', 'caldav_password' => 'p',
        ]);
        Http::fake(['93.184.216.34/*' => Http::response('', 204)]);
        $this->makeAppointment('Hash0001', ['id_caldav_calendar' => 'ev1']);

        $this->cancel('Hash0001')->assertOk()->assertSee(self::CANCELLED);

        Http::assertSentCount(1);
        Http::assertSent(fn (HttpRequest $r) => $r->method() === 'DELETE'
            && $r->url() === 'https://93.184.216.34/cal/ev1.ics'
            && $r->hasHeader('Authorization', 'Basic '.base64_encode('u:p')));
    }

    public function test_caldav_404_looks_the_event_up_by_uid(): void
    {
        UserSetting::query()->where('user_id', $this->provider->id)->update([
            'caldav_sync' => true, 'caldav_url' => 'https://93.184.216.34/cal',
        ]);
        Http::fake([
            'https://93.184.216.34/cal/ev1.ics' => Http::response('', 404),
            'https://93.184.216.34/cal' => Http::response('<d:multistatus><d:response><d:href> /cal/imported.ics </d:href></d:response></d:multistatus>', 207),
            'https://93.184.216.34/cal/imported.ics' => Http::response('', 204),
        ]);
        $this->makeAppointment('Hash0001', ['id_caldav_calendar' => 'ev1']);

        $this->cancel('Hash0001')->assertOk()->assertSee(self::CANCELLED);

        Http::assertSent(fn (HttpRequest $r) => $r->method() === 'REPORT' && str_contains($r->body(), '>ev1</c:text-match>')
            && $r->hasHeader('Depth', '1'));
        Http::assertSent(fn (HttpRequest $r) => $r->method() === 'DELETE' && $r->url() === 'https://93.184.216.34/cal/imported.ics');
    }

    public function test_caldav_url_with_a_private_address_is_not_called(): void
    {
        UserSetting::query()->where('user_id', $this->provider->id)->update([
            'caldav_sync' => true, 'caldav_url' => 'http://127.0.0.1/cal/',
        ]);
        Http::fake();
        $appointment = $this->makeAppointment('Hash0001', ['id_caldav_calendar' => 'ev1']);

        $this->cancel('Hash0001')->assertOk()->assertSee(self::CANCELLED);
        Http::assertNothingSent();
        $this->assertModelMissing($appointment);
    }

    public function test_missing_provider_shows_the_unexpected_issues_page_and_keeps_the_appointment(): void
    {
        // 提供者の ID に提供者でない利用者（顧客）が入っている
        $appointment = $this->makeAppointment('Hash0001', ['provider_id' => $this->customer->id]);

        $this->cancel('Hash0001')->assertOk()->assertSee(self::UNEXPECTED)->assertDontSee(self::CANCELLED);
        $this->assertModelExists($appointment);
    }

    /**
     * 回数制限の境界（Booking_cancellation.php:175-200）。保存済みの回数が 5 以上なら止める（6 回目から）。
     * 記録は保存から 600 秒ちょうどまで残り、601 秒目に消える（CI3 の Cache_file::_get の time() > time + ttl）。
     * 日付の変わり目をまたいでも秒で数える。
     */
    public function test_rate_limit_blocks_the_sixth_attempt_until_600_seconds_after_the_last_one(): void
    {
        $appointment = $this->makeAppointment('Hash0001');

        $this->freezeClock('2026-12-19 23:59:59');
        foreach (range(1, 5) as $_) {
            $this->cancel('Unknown0000')->assertOk()->assertSee(self::NOT_FOUND); // 見つからない回も数える
        }

        // 600 秒後（日付が変わったあと）はまだ記録が残っていて、6 回目は止まる。止まった回も保存し直す
        $this->freezeClock('2026-12-20 00:09:59');
        $this->cancel('Hash0001')->assertOk()->assertSee(self::UNEXPECTED);
        $this->assertModelExists($appointment);

        // 止まった回の保存から 600 秒後も止まる
        $this->freezeClock('2026-12-20 00:19:59');
        $this->cancel('Hash0001')->assertOk()->assertSee(self::UNEXPECTED);
        $this->assertModelExists($appointment);

        // 最後の保存から 601 秒で記録が消え、最初の回として通る
        $this->freezeClock('2026-12-20 00:30:00');
        $this->cancel('Hash0001')->assertOk()->assertSee(self::CANCELLED);
        $this->assertModelMissing($appointment);
    }

    public function test_rate_limit_allows_five_attempts_and_resets_601_seconds_after_the_last_save(): void
    {
        $appointment = $this->makeAppointment('Hash0001');

        $this->freezeClock('2026-12-19 23:59:59');
        foreach (range(1, 4) as $_) {
            $this->cancel('Unknown0000')->assertOk()->assertSee(self::NOT_FOUND);
        }

        // 5 回目（保存済みは 4）は通る
        $this->freezeClock('2026-12-20 00:00:00');
        $this->cancel('Unknown0000')->assertOk()->assertSee(self::NOT_FOUND);

        // 5 回目の保存から 601 秒後は記録が消えている
        $this->freezeClock('2026-12-20 00:10:01');
        $this->cancel('Hash0001')->assertOk()->assertSee(self::CANCELLED);
        $this->assertModelMissing($appointment);
    }

    public function test_rate_limit_is_counted_per_ip(): void
    {
        $appointment = $this->makeAppointment('Hash0001');

        foreach (range(1, 5) as $_) {
            $this->withServerVariables(['REMOTE_ADDR' => '10.0.0.1'])->cancel('Unknown0000')->assertOk();
        }
        $this->withServerVariables(['REMOTE_ADDR' => '10.0.0.1'])->cancel('Hash0001')->assertSee(self::UNEXPECTED);
        $this->assertModelExists($appointment);

        $this->withServerVariables(['REMOTE_ADDR' => '10.0.0.2'])->cancel('Hash0001')->assertSee(self::CANCELLED);
        $this->assertModelMissing($appointment);
    }
}
