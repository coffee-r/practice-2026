<?php

namespace Tests\Feature;

use App\Models\Appointment;
use App\Models\BlockedPeriod;
use App\Models\Service;
use App\Models\Setting;
use App\Models\User;
use App\Models\UserSetting;
use Carbon\CarbonImmutable;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Hash;
use Tests\TestCase;

class BookingAvailabilityTest extends TestCase
{
    use RefreshDatabase;

    private const ALL_DAYS = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday'];

    private int $seq = 0;

    private Service $service;

    private User $provider;

    /** 8〜14日先の月曜日（予約の上限 90 日の内側）。 */
    private string $monday;

    protected function setUp(): void
    {
        parent::setUp();

        // 今は clock.env の日時（legacy の採取と同じ）に固定する。境界のテストは各テストで固定し直す。
        $this->freezeClock();
        $this->monday = CarbonImmutable::today()->next(CarbonImmutable::MONDAY)->addWeek()->format('Y-m-d');
        Setting::query()->insert([
            ['name' => 'book_advance_timeout', 'value' => '0'],
            ['name' => 'future_booking_limit', 'value' => '90'],
        ]);
        User::query()->create([
            'name' => 'Admin', 'username' => 'administrator', 'email' => 'admin@example.org',
            'password' => Hash::make('administrator'), 'role' => 'admin',
        ]);
        $this->service = $this->makeService();
        $this->provider = $this->makeProvider('Jane', '09:00', '11:00', [$this->service]);
    }

    private function makeService(int $attendants = 1): Service
    {
        return Service::query()->create(['name' => 'Session '.(++$this->seq), 'duration' => 30, 'slot_interval' => 30, 'attendants_number' => $attendants]);
    }

    /**
     * @param  list<Service>  $services
     * @param  list<string>  $days
     */
    private function makeProvider(string $firstName, string $start, string $end, array $services, array $days = self::ALL_DAYS, bool $private = false, string $role = 'provider'): User
    {
        $provider = User::query()->create([
            'name' => $firstName, 'first_name' => $firstName, 'last_name' => 'Doe',
            'email' => strtolower($firstName).(++$this->seq).'@example.org', 'timezone' => 'UTC',
            'password' => Hash::make('secret123'), 'role' => $role, 'is_private' => $private,
        ]);
        $plan = [];
        foreach ($days as $day) {
            $plan[$day] = ['start' => $start, 'end' => $end, 'breaks' => []];
        }
        UserSetting::query()->create(['user_id' => $provider->id, 'username' => 'p'.$this->seq, 'working_plan' => json_encode($plan)]);
        $provider->services()->attach(array_map(fn (Service $s) => $s->id, $services));

        return $provider;
    }

    /**
     * @param  array<string, mixed>  $overrides
     * @return array<string, mixed>
     */
    private function hoursBody(array $overrides = []): array
    {
        return array_merge(['provider_id' => $this->provider->id, 'service_id' => $this->service->id, 'selected_date' => $this->monday], $overrides);
    }

    private function book(User $provider, string $start, string $end, ?Service $service = null): Appointment
    {
        return Appointment::query()->create([
            'start_datetime' => $start, 'end_datetime' => $end,
            'provider_id' => $provider->id, 'service_id' => ($service ?? $this->service)->id, 'is_unavailability' => false,
        ]);
    }

    private function datesUrl(array $query): string
    {
        return '/booking/get_unavailable_dates?'.http_build_query($query);
    }

    // ---- get_available_hours ----

    public function test_hours_of_a_provider(): void
    {
        $this->postJson('/booking/get_available_hours', $this->hoursBody())
            ->assertOk()->assertExactJson(['09:00', '09:30', '10:00', '10:30']);

        // ID は数字の文字列でもよい
        $this->postJson('/booking/get_available_hours', $this->hoursBody(['provider_id' => (string) $this->provider->id, 'service_id' => (string) $this->service->id]))
            ->assertOk()->assertExactJson(['09:00', '09:30', '10:00', '10:30']);
    }

    public function test_hours_without_csrf_token(): void
    {
        $this->post('/booking/get_available_hours', $this->hoursBody())
            ->assertOk()->assertExactJson(['09:00', '09:30', '10:00', '10:30']);
    }

    public function test_no_provider_returns_empty(): void
    {
        foreach ([null, '', '0', 0] as $providerId) {
            $this->postJson('/booking/get_available_hours', $this->hoursBody(['provider_id' => $providerId, 'service_id' => 999]))
                ->assertOk()->assertExactJson([]);
        }
    }

    public function test_any_provider_merges_hours_of_public_providers_offering_the_service(): void
    {
        $other = $this->makeService();
        $this->makeProvider('Adam', '10:00', '12:00', [$this->service]);
        $this->makeProvider('Bob', '07:00', '08:00', [$other]);            // サービスが違う
        $this->makeProvider('Carl', '06:00', '07:00', [$this->service], private: true); // 非公開
        $this->makeProvider('Dan', '05:00', '06:00', []);                  // サービスなし
        $this->makeProvider('Eve', '04:00', '05:00', [$this->service], role: 'secretary'); // 提供者でない

        $this->postJson('/booking/get_available_hours', $this->hoursBody(['provider_id' => 'any-provider']))
            ->assertOk()->assertExactJson(['09:00', '09:30', '10:00', '10:30', '11:00', '11:30']);

        $this->postJson('/booking/get_available_hours', $this->hoursBody(['provider_id' => 'any-provider', 'service_id' => $other->id]))
            ->assertOk()->assertExactJson(['07:00', '07:30']);
    }

    public function test_any_provider_with_no_matching_provider_is_empty(): void
    {
        $other = $this->makeService();

        $this->postJson('/booking/get_available_hours', $this->hoursBody(['provider_id' => 'any-provider', 'service_id' => $other->id]))
            ->assertOk()->assertExactJson([]);
    }

    public function test_manage_mode_excludes_the_appointment(): void
    {
        $appointment = $this->book($this->provider, "{$this->monday} 09:30:00", "{$this->monday} 10:00:00");
        $without = ['09:00', '10:00', '10:30'];
        $with = ['09:00', '09:30', '10:00', '10:30'];

        $cases = [
            [[], $without],
            [['manage_mode' => false, 'appointment_id' => $appointment->id], $without],
            [['manage_mode' => true, 'appointment_id' => $appointment->id], $with],
            [['manage_mode' => true, 'appointment_id' => (string) $appointment->id], $with],
            [['manage_mode' => '1', 'appointment_id' => $appointment->id], $with],
            // legacy は manage_mode をそのまま真偽として読むので、文字列の 'false' は真
            [['manage_mode' => 'false', 'appointment_id' => $appointment->id], $with],
            [['manage_mode' => true], $without],
            [['manage_mode' => true, 'appointment_id' => ''], $without],
        ];
        foreach ($cases as [$extra, $expected]) {
            $this->postJson('/booking/get_available_hours', $this->hoursBody($extra))
                ->assertOk()->assertExactJson($expected);
        }

        $this->postJson('/booking/get_available_hours', $this->hoursBody(['provider_id' => 'any-provider', 'manage_mode' => true, 'appointment_id' => $appointment->id]))
            ->assertOk()->assertExactJson($with);
    }

    public function test_manage_mode_excludes_the_appointment_for_multiple_attendants(): void
    {
        $group = $this->makeService(1 + 1);
        $this->provider->services()->attach($group->id);
        $a = $this->book($this->provider, "{$this->monday} 09:00:00", "{$this->monday} 09:30:00", $group);
        $this->book($this->provider, "{$this->monday} 09:00:00", "{$this->monday} 09:30:00", $group);
        $b = $this->book($this->provider, "{$this->monday} 10:00:00", "{$this->monday} 10:30:00");

        $body = $this->hoursBody(['service_id' => $group->id]);
        $this->postJson('/booking/get_available_hours', $body)->assertOk()->assertExactJson(['09:30', '10:30']);
        $this->postJson('/booking/get_available_hours', $body + ['manage_mode' => true, 'appointment_id' => $a->id])
            ->assertOk()->assertExactJson(['09:00', '09:30', '10:30']);
        $this->postJson('/booking/get_available_hours', $body + ['manage_mode' => true, 'appointment_id' => $b->id])
            ->assertOk()->assertExactJson(['09:30', '10:00', '10:30']);
    }

    public function test_date_with_time_is_rejected_only_for_single_attendant_services(): void
    {
        $this->postJson('/booking/get_available_hours', $this->hoursBody(['selected_date' => "{$this->monday} 10:00"]))
            ->assertStatus(400)->assertExactJson(['success' => false, 'message' => 'Invalid date format provided.']);

        // 複数人のサービスでは形を確かめず、時刻つきの日付は DB の照会で落ちる（legacy も 500）
        $group = $this->makeService(1 + 1);
        $this->provider->services()->attach($group->id);
        $this->postJson('/booking/get_available_hours', $this->hoursBody(['service_id' => $group->id, 'selected_date' => "{$this->monday} 10:00"]))
            ->assertStatus(500);
    }

    public function test_past_date_and_beyond_the_limit_are_empty(): void
    {
        $this->postJson('/booking/get_available_hours', $this->hoursBody(['selected_date' => '2020-01-06']))->assertOk()->assertExactJson([]);
        $far = CarbonImmutable::today()->addDays(120)->format('Y-m-d');
        $this->postJson('/booking/get_available_hours', $this->hoursBody(['selected_date' => $far]))->assertOk()->assertExactJson([]);
    }

    public function test_hours_input_errors_are_400(): void
    {
        $cases = [
            [['provider_id' => true], "Request parameter 'provider_id' must be of type string or numeric."],
            [['provider_id' => ['x']], "Request parameter 'provider_id' must be of type string or numeric."],
            [['service_id' => null], "Request parameter 'service_id' is required and cannot be empty."],
            [['service_id' => ''], "Request parameter 'service_id' is required and cannot be empty."],
            [['service_id' => 'abc'], "Request parameter 'service_id' must be of type numeric."],
            [['selected_date' => null], "Request parameter 'selected_date' is required and cannot be empty."],
            [['selected_date' => 'not-a-date'], "Request parameter 'selected_date' must be of type date."],
            [['manage_mode' => 'maybe'], "Request parameter 'manage_mode' must be of type bool."],
            [['appointment_id' => 'abc'], "Request parameter 'appointment_id' must be of type numeric."],
            // 確かめる順は provider_id、service_id、selected_date、manage_mode、appointment_id
            [['service_id' => 'abc', 'selected_date' => 'not-a-date'], "Request parameter 'service_id' must be of type numeric."],
            [['selected_date' => 'not-a-date', 'manage_mode' => 'maybe'],"Request parameter 'selected_date' must be of type date."],
            [['manage_mode' => 'maybe', 'appointment_id' => 'abc'], "Request parameter 'manage_mode' must be of type bool."],
            [['provider_id' => 999], 'The provided provider ID was not found in the database: 999'],
            [['provider_id' => '0999'], 'The provided provider ID was not found in the database: 999'],
            [['service_id' => 999], 'The provided service ID was not found in the database: 999'],
            // 日付の形は先頭から確かめる
            [['selected_date' => "Mon {$this->monday}"], 'Invalid date format provided.'],
            // サービスを先に探す
            [['provider_id' => 999, 'service_id' => 998], 'The provided service ID was not found in the database: 998'],
            // 提供者でない利用者の ID（DIV-S15-04）
            [['provider_id' => 1], 'The provided provider ID was not found in the database: 1'],
        ];
        foreach ($cases as [$extra, $message]) {
            $this->postJson('/booking/get_available_hours', $this->hoursBody($extra))
                ->assertStatus(400)->assertExactJson(['success' => false, 'message' => $message]);
        }
    }

    public function test_bool_like_manage_mode_values_are_accepted(): void
    {
        foreach (['true', 'FALSE', '0', '1', 'yes', 'No', false, 1] as $value) {
            $this->postJson('/booking/get_available_hours', $this->hoursBody(['manage_mode' => $value]))->assertOk();
        }
    }

    public function test_non_numeric_provider_id_is_500(): void
    {
        $this->postJson('/booking/get_available_hours', $this->hoursBody(['provider_id' => 'abc']))
            ->assertStatus(500)
            ->assertExactJson(['success' => false, 'message' => 'An error occurred while processing your request. Please try again later.']);
    }

    public function test_get_hours_is_405(): void
    {
        $this->getJson('/booking/get_available_hours?'.http_build_query($this->hoursBody()))
            ->assertStatus(405)
            ->assertHeader('Allow', 'POST')
            ->assertExactJson([
                'success' => false,
                'message' => 'The GET method is not supported for route booking/get_available_hours. Supported methods: POST.',
            ]);
    }

    public function test_booking_disabled_is_403(): void
    {
        Setting::query()->insert(['name' => 'disable_booking', 'value' => '1']);

        $this->postJson('/booking/get_available_hours', $this->hoursBody())
            ->assertStatus(403)->assertExactJson(['success' => false, 'message' => 'Forbidden']);
        $this->getJson($this->datesUrl(['provider_id' => $this->provider->id, 'service_id' => $this->service->id, 'selected_date' => $this->monday]))
            ->assertStatus(403)->assertExactJson(['success' => false, 'message' => 'Forbidden']);
        // 入力の誤りより先に 403
        $this->postJson('/booking/get_available_hours', [])
            ->assertStatus(403);
    }

    public function test_booking_enabled_when_setting_is_zero(): void
    {
        Setting::query()->insert(['name' => 'disable_booking', 'value' => '0']);

        $this->postJson('/booking/get_available_hours', $this->hoursBody())->assertOk();
    }

    // ---- get_unavailable_dates ----

    public function test_unavailable_dates_of_a_future_month(): void
    {
        $month = CarbonImmutable::today()->addMonthNoOverflow()->startOfMonth();
        $mondaysOnly = $this->makeProvider('Mona', '09:00', '11:00', [$this->service], ['monday']);

        $expected = [];
        for ($d = $month; $d->month === $month->month; $d = $d->addDay()) {
            if (! $d->isMonday()) {
                $expected[] = $d->format('Y-m-d');
            }
        }

        $this->getJson($this->datesUrl(['provider_id' => $mondaysOnly->id, 'service_id' => $this->service->id, 'selected_date' => $month->format('Y-m-15')]))
            ->assertOk()->assertExactJson($expected);

        // どの提供者でもよいなら、毎日働く Jane がいるので空いていない日はない
        $this->getJson($this->datesUrl(['provider_id' => 'any-provider', 'service_id' => $this->service->id, 'selected_date' => $month->format('Y-m-d')]))
            ->assertOk()->assertExactJson([]);
    }

    public function test_unavailable_dates_with_a_blocked_day(): void
    {
        BlockedPeriod::query()->create(['name' => 'Closed', 'start_datetime' => "{$this->monday} 00:00:00", 'end_datetime' => "{$this->monday} 23:59:00"]);
        $month = CarbonImmutable::parse($this->monday);
        $query = ['service_id' => $this->service->id, 'selected_date' => $this->monday];

        $body = $this->getJson($this->datesUrl($query + ['provider_id' => $this->provider->id]))->assertOk()->json();
        $this->assertContains($this->monday, $body);
        $this->assertNotContains($month->addDay()->format('Y-m-d'), $body);

        $body = $this->getJson($this->datesUrl($query + ['provider_id' => 'any-provider']))->assertOk()->json();
        $this->assertContains($this->monday, $body);
        $this->assertNotContains($month->addDay()->format('Y-m-d'), $body);
    }

    /**
     * @return list<string>
     */
    private function daysOf(string $from, string $to): array
    {
        $days = [];
        for ($d = CarbonImmutable::parse($from); $d->lte(CarbonImmutable::parse($to)); $d = $d->addDay()) {
            $days[] = $d->format('Y-m-d');
        }

        return $days;
    }

    /**
     * @param  array<string, mixed>  $extra
     */
    private function unavailableDatesOf(string $selectedDate, array $extra = []): \Illuminate\Testing\TestResponse
    {
        return $this->getJson($this->datesUrl(array_merge(['provider_id' => $this->provider->id, 'service_id' => $this->service->id, 'selected_date' => $selectedDate], $extra)));
    }

    // ---- 時刻の境界（slice.json の time_logic。期待値は legacy のコードを読んで決めた） ----

    /** Booking.php:844 今日の 0:00 より前の日は過去。今日は空きがあれば並べない。 */
    public function test_time_past_days_are_listed_but_today_is_not(): void
    {
        $this->freezeClock('2027-03-10 00:00:00');
        $this->unavailableDatesOf('2027-03-10')->assertOk()->assertExactJson($this->daysOf('2027-03-01', '2027-03-09'));

        // 日付が変わる直前は 9 日も今日なので過去ではない（空きが残っていないので並ぶ）。10 日は空きがある。
        $this->freezeClock('2027-03-09 23:59:59');
        $this->unavailableDatesOf('2027-03-10')->assertOk()->assertExactJson($this->daysOf('2027-03-01', '2027-03-09'));
        $this->postJson('/booking/get_available_hours', $this->hoursBody(['selected_date' => '2027-03-09']))->assertOk()->assertExactJson([]);
    }

    /**
     * Booking.php:844 過去かどうかはサーバーの日付（UTC）で決める。提供者の時刻帯では今日でまだ空きがあっても、
     * サーバーで昨日なら空いていない日に並ぶ。
     */
    public function test_time_past_days_use_the_server_date_not_the_provider_timezone(): void
    {
        $ny = $this->makeProvider('York', '20:00', '22:00', [$this->service]);
        $ny->update(['timezone' => 'America/New_York']);
        // UTC の 3/10 00:30 は New York の 3/9 19:30
        $this->freezeClock('2027-03-10 00:30:00');

        $this->postJson('/booking/get_available_hours', $this->hoursBody(['provider_id' => $ny->id, 'selected_date' => '2027-03-09']))
            ->assertOk()->assertExactJson(['20:00', '20:30', '21:00', '21:30']);
        $this->unavailableDatesOf('2027-03-10', ['provider_id' => $ny->id])
            ->assertOk()->assertExactJson($this->daysOf('2027-03-01', '2027-03-09'));
    }

    /** Availability.php:606 枠の開始が 今 + book_advance_timeout 分 と同じかそれより前なら除く。 */
    public function test_time_advance_timeout_boundary(): void
    {
        $this->freezeClock('2027-03-10 09:29:59');
        $this->postJson('/booking/get_available_hours', $this->hoursBody(['selected_date' => '2027-03-10']))
            ->assertOk()->assertExactJson(['09:30', '10:00', '10:30']);

        $this->freezeClock('2027-03-10 09:30:00');
        $this->postJson('/booking/get_available_hours', $this->hoursBody(['selected_date' => '2027-03-10']))
            ->assertOk()->assertExactJson(['10:00', '10:30']);
    }

    /** Availability.php:606 book_advance_timeout で境界が日付をまたぐ。 */
    public function test_time_advance_timeout_across_midnight(): void
    {
        Setting::query()->where('name', 'book_advance_timeout')->update(['value' => '60']);
        $early = $this->makeProvider('Early', '00:00', '02:00', [$this->service]);
        $body = $this->hoursBody(['provider_id' => $early->id, 'selected_date' => '2027-03-10']);

        $this->freezeClock('2027-03-09 22:59:59');
        $this->postJson('/booking/get_available_hours', $body)->assertOk()->assertExactJson(['00:00', '00:30', '01:00', '01:30']);

        $this->freezeClock('2027-03-09 23:00:00');
        $this->postJson('/booking/get_available_hours', $body)->assertOk()->assertExactJson(['00:30', '01:00', '01:30']);
    }

    /** Booking.php:844、872、Availability.php:606 月末。今日の空きがなくなると月の全部が空かない。 */
    public function test_time_last_day_of_month(): void
    {
        $this->freezeClock('2027-02-28 10:29:59');
        $this->unavailableDatesOf('2027-02-28')->assertOk()->assertExactJson($this->daysOf('2027-02-01', '2027-02-27'));

        $this->freezeClock('2027-02-28 10:30:00');
        $this->unavailableDatesOf('2027-02-28')->assertOk()->assertExactJson(['is_month_unavailable' => true]);

        // 月が変わる前後。翌月の 1 日は前の日の終わりにはまだ過去でなく、空きがある。
        $this->freezeClock('2027-02-28 23:59:59');
        $this->unavailableDatesOf('2027-03-01')->assertOk()->assertExactJson([]);

        $this->freezeClock('2027-03-01 00:00:00');
        $this->unavailableDatesOf('2027-02-15')->assertOk()->assertExactJson(['is_month_unavailable' => true]);
        $this->unavailableDatesOf('2027-03-01')->assertOk()->assertExactJson([]);
    }

    /** Availability.php:645、649 選んだ日の 0:00 が 今 + future_booking_limit 日 と同じかそれより後なら空きなし。 */
    public function test_time_future_booking_limit_boundary(): void
    {
        $this->freezeClock('2027-03-10 00:00:00'); // 上限は 2027-06-08 00:00:00
        $this->postJson('/booking/get_available_hours', $this->hoursBody(['selected_date' => '2027-06-07']))
            ->assertOk()->assertExactJson(['09:00', '09:30', '10:00', '10:30']);
        $this->postJson('/booking/get_available_hours', $this->hoursBody(['selected_date' => '2027-06-08']))
            ->assertOk()->assertExactJson([]);

        $this->freezeClock('2027-03-10 00:00:01');
        $this->postJson('/booking/get_available_hours', $this->hoursBody(['selected_date' => '2027-06-08']))
            ->assertOk()->assertExactJson(['09:00', '09:30', '10:00', '10:30']);

        // 空いていない日では、上限より後の日が並ぶ
        $this->freezeClock('2027-03-10 12:00:00');
        $this->unavailableDatesOf('2027-06-01')->assertOk()->assertExactJson($this->daysOf('2027-06-09', '2027-06-30'));
    }

    public function test_month_without_availability(): void
    {
        $query = ['service_id' => $this->service->id];
        $this->getJson($this->datesUrl($query + ['provider_id' => $this->provider->id, 'selected_date' => '2020-01-15']))
            ->assertOk()->assertExactJson(['is_month_unavailable' => true]);
        $this->getJson($this->datesUrl($query + ['provider_id' => $this->provider->id, 'selected_date' => '2030-01-01']))
            ->assertOk()->assertExactJson(['is_month_unavailable' => true]);
        // 過去の月だけなら提供者を探さない（legacy と同じ）
        $this->getJson($this->datesUrl($query + ['provider_id' => 999, 'selected_date' => '2020-01-15']))
            ->assertOk()->assertExactJson(['is_month_unavailable' => true]);
        // サービスを持つ提供者がいない
        $other = $this->makeService();
        $next = CarbonImmutable::today()->addMonthNoOverflow()->format('Y-m-d');
        $this->getJson($this->datesUrl(['provider_id' => 'any-provider', 'service_id' => $other->id, 'selected_date' => $next]))
            ->assertOk()->assertExactJson(['is_month_unavailable' => true]);
    }

    public function test_unavailable_dates_manage_mode(): void
    {
        $month = CarbonImmutable::parse($this->monday);
        $busy = $this->makeProvider('Busy', '09:00', '09:30', [$this->service], ['monday']);
        $appointment = $this->book($busy, "{$this->monday} 09:00:00", "{$this->monday} 09:30:00");
        $query = ['provider_id' => $busy->id, 'service_id' => $this->service->id, 'selected_date' => $month->format('Y-m-d'), 'appointment_id' => $appointment->id];

        $this->assertContains($this->monday, $this->getJson($this->datesUrl($query))->assertOk()->json());
        $this->assertContains($this->monday, $this->getJson($this->datesUrl($query + ['manage_mode' => 'false']))->assertOk()->json());
        $this->assertNotContains($this->monday, $this->getJson($this->datesUrl($query + ['manage_mode' => 'true']))->assertOk()->json());
        $this->assertNotContains($this->monday, $this->getJson($this->datesUrl($query + ['manage_mode' => '1']))->assertOk()->json());
    }

    public function test_unavailable_dates_input_errors_are_400(): void
    {
        $base = ['provider_id' => $this->provider->id, 'service_id' => $this->service->id, 'selected_date' => $this->monday];
        $cases = [
            [['provider_id' => ['x']], "Request parameter 'provider_id' must be of type string or numeric."],
            [['selected_date' => null], "Request parameter 'selected_date' is required and cannot be empty."],
            [['selected_date' => 'nope'], "Request parameter 'selected_date' must be of type date."],
            [['service_id' => null], "Request parameter 'service_id' is required and cannot be empty."],
            [['service_id' => 'abc'], "Request parameter 'service_id' must be of type numeric."],
            [['appointment_id' => 'abc'], "Request parameter 'appointment_id' must be of type numeric."],
            [['manage_mode' => 'maybe'], "Request parameter 'manage_mode' must be of type bool."],
            // 確かめる順は provider_id、service_id、appointment_id、manage_mode、selected_date
            [['appointment_id' => 'abc', 'manage_mode' => 'maybe'], "Request parameter 'appointment_id' must be of type numeric."],
            [['manage_mode' => 'maybe', 'selected_date' => 'nope'], "Request parameter 'manage_mode' must be of type bool."],
            [['service_id' => 'abc', 'appointment_id' => 'abc'], "Request parameter 'service_id' must be of type numeric."],
            [['provider_id' => 999], 'The provided provider ID was not found in the database: 999'],
            [['provider_id' => 1], 'The provided provider ID was not found in the database: 1'],
            [['service_id' => 999], 'The provided service ID was not found in the database: 999'],
        ];
        foreach ($cases as [$extra, $message]) {
            $query = array_filter(array_merge($base, $extra), fn ($v) => $v !== null);
            $this->getJson($this->datesUrl($query))
                ->assertStatus(400)->assertExactJson(['success' => false, 'message' => $message]);
        }
    }

    public function test_unavailable_dates_without_provider_is_500(): void
    {
        $this->getJson($this->datesUrl(['service_id' => $this->service->id, 'selected_date' => $this->monday]))
            ->assertStatus(500)
            ->assertExactJson(['success' => false, 'message' => 'An error occurred while processing your request. Please try again later.']);
    }

    public function test_post_unavailable_dates_is_405(): void
    {
        $this->postJson('/booking/get_unavailable_dates', ['provider_id' => $this->provider->id, 'service_id' => $this->service->id, 'selected_date' => $this->monday])
            ->assertStatus(405)
            ->assertExactJson([
                'success' => false,
                'message' => 'The POST method is not supported for route booking/get_unavailable_dates. Supported methods: GET, HEAD.',
            ]);
    }
}
