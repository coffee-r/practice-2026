<?php

namespace Tests\Unit;

use App\Models\Service;
use App\Models\Setting;
use App\Models\User;
use App\Models\UserSetting;
use App\UseCases\Shared\UserAccountService;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Hash;
use Tests\TestCase;

class UserAccountServiceTest extends TestCase
{
    use RefreshDatabase;

    private UserAccountService $svc;

    protected function setUp(): void
    {
        parent::setUp();
        $this->svc = new UserAccountService;
    }

    private function makeUser(string $role, string $email, array $extra = []): User
    {
        return User::query()->create(array_merge([
            'name' => 'U',
            'email' => $email,
            'password' => Hash::make('secret123'),
            'role' => $role,
        ], $extra));
    }

    private function setSettings(array $values): void
    {
        foreach ($values as $name => $value) {
            Setting::query()->updateOrCreate(['name' => $name], ['value' => $value]);
        }
    }

    // ---- searchableColumns ----

    public function test_searchable_columns_with_and_without_staff_columns(): void
    {
        $base = ['first_name', 'last_name', 'raw:full_name', 'email', 'phone_number', 'address', 'city', 'zip_code', 'notes'];

        $this->assertSame([...$base, 'mobile_number', 'state'], $this->svc->searchableColumns());
        $this->assertSame([...$base, 'mobile_number', 'state'], $this->svc->searchableColumns(true));
        $this->assertSame($base, $this->svc->searchableColumns(false));
    }

    // ---- decodeUserFields ----

    public function test_decode_user_fields_maps_every_api_key(): void
    {
        $data = [
            'firstName' => 'Alice', 'lastName' => 'Smith', 'email' => 'a@x.org',
            'mobile' => 'm', 'phone' => 'p', 'address' => 'ad', 'city' => 'c', 'state' => 's',
            'zip' => 'z', 'notes' => 'n', 'timezone' => 'Asia/Tokyo', 'language' => 'japanese',
            'isPrivate' => 1, 'ldapDn' => 'cn=a',
            'customField1' => 'c1', 'customField2' => 'c2', 'customField3' => 'c3',
            'customField4' => 'c4', 'customField5' => 'c5',
            'unknown' => 'ignored',
        ];

        $result = $this->svc->decodeUserFields($data, ['role' => 'customer', 'city' => 'old']);

        $this->assertEquals([
            'role' => 'customer',
            'first_name' => 'Alice', 'last_name' => 'Smith', 'email' => 'a@x.org',
            'mobile_number' => 'm', 'phone_number' => 'p', 'address' => 'ad', 'city' => 'c', 'state' => 's',
            'zip_code' => 'z', 'notes' => 'n', 'timezone' => 'Asia/Tokyo', 'language' => 'japanese',
            'is_private' => true, 'ldap_dn' => 'cn=a',
            'custom_field_1' => 'c1', 'custom_field_2' => 'c2', 'custom_field_3' => 'c3',
            'custom_field_4' => 'c4', 'custom_field_5' => 'c5',
            'name' => 'Alice Smith',
        ], $result);
        $this->assertSame(true, $result['is_private']);
        $this->assertSame('Alice Smith', $result['name']);
        $this->assertArrayNotHasKey('unknown', $result);
    }

    public function test_decode_user_fields_keeps_defaults_and_builds_name(): void
    {
        $result = $this->svc->decodeUserFields(['lastName' => 'Smith'], ['first_name' => 'Old', 'city' => 'Kyoto']);
        $this->assertSame('Old Smith', $result['name']);
        $this->assertSame('Kyoto', $result['city']);
        $this->assertSame(false, $result['is_private']);

        $this->assertSame('Alice', $this->svc->decodeUserFields(['firstName' => 'Alice'], [])['name']);
        $this->assertSame('Smith', $this->svc->decodeUserFields(['lastName' => 'Smith'], [])['name']);
        $this->assertSame('User', $this->svc->decodeUserFields([], [])['name']);
        $this->assertSame('User', $this->svc->decodeUserFields(['firstName' => '', 'lastName' => ''], [])['name']);

        $this->assertSame(true, $this->svc->decodeUserFields([], ['is_private' => 1])['is_private']);
        $this->assertSame(false, $this->svc->decodeUserFields(['isPrivate' => 0], ['is_private' => true])['is_private']);
        $this->assertSame('User', $this->svc->decodeUserFields(['firstName' => ['bad'], 'lastName' => 123], [])['name']);
    }

    // ---- decodeSettings ----

    public function test_decode_settings_maps_simple_boolean_and_json_keys(): void
    {
        $input = ['settings' => [
            'username' => 'u', 'password' => 'p', 'calendarView' => 'table',
            'googleToken' => 'gt', 'googleCalendar' => 'gc', 'caldavUrl' => 'cu',
            'caldavUsername' => 'cn', 'caldavPassword' => 'cp',
            'syncFutureDays' => 10, 'syncPastDays' => 5,
            'notifications' => 'false', 'googleSync' => '1', 'caldavSync' => 'yes',
            'workingPlan' => ['monday' => null], 'workingPlanExceptions' => [],
            'other' => 'x',
        ]];

        $result = $this->svc->decodeSettings($input, ['keep' => 'k', 'username' => 'old']);

        $this->assertSame([
            'keep' => 'k', 'username' => 'u',
            'password' => 'p', 'calendar_view' => 'table', 'google_token' => 'gt', 'google_calendar' => 'gc',
            'caldav_url' => 'cu', 'caldav_username' => 'cn', 'caldav_password' => 'cp',
            'sync_future_days' => 10, 'sync_past_days' => 5,
            'notifications' => false, 'google_sync' => true, 'caldav_sync' => true,
            'working_plan' => '{"monday":null}', 'working_plan_exceptions' => '[]',
        ], $result);
    }

    public function test_decode_settings_ignores_missing_or_non_array_settings(): void
    {
        $defaults = ['username' => 'old', 'notifications' => true];

        $this->assertSame($defaults, $this->svc->decodeSettings([], $defaults));
        $this->assertSame($defaults, $this->svc->decodeSettings(['settings' => 'x'], $defaults));
        $this->assertSame($defaults, $this->svc->decodeSettings(['settings' => []], $defaults));
        $this->assertSame(['notifications' => true], $this->svc->decodeSettings(['settings' => ['notifications' => 'on']], []));
    }

    // ---- validateCustomer ----

    public function test_validate_customer_checks_each_required_setting(): void
    {
        $full = [
            'first_name' => 'A', 'last_name' => 'B', 'email' => 'a@x.org', 'phone_number' => '1',
            'address' => 'ad', 'city' => 'c', 'zip_code' => 'z',
        ];
        $checks = [
            'require_first_name' => 'first_name',
            'require_last_name' => 'last_name',
            'require_email' => 'email',
            'require_phone_number' => 'phone_number',
            'require_address' => 'address',
            'require_city' => 'city',
            'require_zip_code' => 'zip_code',
        ];

        // No settings at all: nothing is required.
        $this->assertNull($this->svc->validateCustomer([]));

        $this->setSettings(array_fill_keys(array_keys($checks), '0'));
        $this->assertNull($this->svc->validateCustomer([]));

        foreach ($checks as $setting => $field) {
            $this->setSettings(array_fill_keys(array_keys($checks), '0'));
            $this->setSettings([$setting => '1']);

            $missing = $full;
            unset($missing[$field]);
            $this->assertSame('Not all required fields are provided.', $this->svc->validateCustomer($missing), $setting);
            $this->assertNull($this->svc->validateCustomer($full), $setting);
        }
    }

    public function test_validate_customer_email_format_and_uniqueness(): void
    {
        $this->assertSame('Invalid email address provided: nope', $this->svc->validateCustomer(['email' => 'nope']));
        $this->assertNull($this->svc->validateCustomer(['email' => '']));
        $this->assertNull($this->svc->validateCustomer(['email' => null]));

        $owner = $this->makeUser('customer', 'dup@x.org');
        $this->makeUser('provider', 'staff@x.org');

        $inUse = 'The provided email address is already in use, please use a different one.';
        $this->assertSame($inUse, $this->svc->validateCustomer(['email' => 'dup@x.org']));
        $this->assertSame($inUse, $this->svc->validateCustomer(['email' => 'dup@x.org'], $owner->id + 1000));
        $this->assertNull($this->svc->validateCustomer(['email' => 'dup@x.org'], $owner->id));
        $this->assertNull($this->svc->validateCustomer(['email' => 'staff@x.org']));
        $this->assertNull($this->svc->validateCustomer(['email' => 'free@x.org']));
    }

    // ---- validateStaff ----

    public function test_validate_staff_required_fields_and_email(): void
    {
        $ok = ['first_name' => 'A', 'last_name' => 'B', 'email' => 'p@x.org'];
        $settings = ['password' => 'secret12'];
        $missing = 'Not all required fields are provided.';

        $this->assertNull($this->svc->validateStaff($ok, $settings, 'provider'));
        foreach (['first_name', 'last_name', 'email'] as $field) {
            $f = $ok;
            $f[$field] = '';
            $this->assertSame($missing, $this->svc->validateStaff($f, $settings, 'provider'), $field);
        }

        $this->assertSame(
            'Invalid email address provided: bad',
            $this->svc->validateStaff([...$ok, 'email' => 'bad'], $settings, 'provider'),
        );
        $this->assertSame(
            'Invalid email address provided: ',
            $this->svc->validateStaff([...$ok, 'email' => ['bad']], $settings, 'provider'),
        );
    }

    public function test_validate_staff_username_uniqueness(): void
    {
        $ok = ['first_name' => 'A', 'last_name' => 'B', 'email' => 'new@x.org'];
        $owner = $this->makeUser('provider', 'p@x.org');
        UserSetting::query()->create(['user_id' => $owner->id, 'username' => 'taken']);

        $inUse = 'The provided username is already in use, please use a different one.';
        $this->assertSame($inUse, $this->svc->validateStaff($ok, ['username' => 'taken', 'password' => 'secret12'], 'provider'));
        $this->assertSame($inUse, $this->svc->validateStaff($ok, ['username' => 'taken'], 'provider', $owner->id + 1000));
        $this->assertNull($this->svc->validateStaff($ok, ['username' => 'taken'], 'provider', $owner->id));
        $this->assertNull($this->svc->validateStaff($ok, ['username' => 'free', 'password' => 'secret12'], 'provider'));
        $this->assertNull($this->svc->validateStaff($ok, ['username' => '', 'password' => 'secret12'], 'provider'));
    }

    public function test_validate_staff_password_rules(): void
    {
        $ok = ['first_name' => 'A', 'last_name' => 'B', 'email' => 'p@x.org'];

        $this->assertSame(7, UserAccountService::MIN_PASSWORD_LENGTH);
        $this->assertSame(
            'The secretary password must be at least 7 characters long.',
            $this->svc->validateStaff($ok, ['password' => '123456'], 'secretary'),
        );
        $this->assertSame(
            'The secretary password must be at least 7 characters long.',
            $this->svc->validateStaff($ok, ['password' => '123456'], 'secretary', 5),
        );
        $this->assertNull($this->svc->validateStaff($ok, ['password' => '1234567'], 'secretary'));

        $empty = 'The admin password cannot be empty when inserting a new record.';
        $this->assertSame($empty, $this->svc->validateStaff($ok, [], 'admin'));
        $this->assertSame($empty, $this->svc->validateStaff($ok, ['password' => ''], 'admin'));
        $this->assertSame($empty, $this->svc->validateStaff($ok, ['password' => null], 'admin'));
        $this->assertNull($this->svc->validateStaff($ok, [], 'admin', 5));
        $this->assertNull($this->svc->validateStaff($ok, ['password' => ''], 'admin', 5));
    }

    public function test_validate_staff_calendar_view_and_email_uniqueness(): void
    {
        $ok = ['first_name' => 'A', 'last_name' => 'B', 'email' => 'p@x.org'];
        $pw = ['password' => 'secret12'];

        $this->assertNull($this->svc->validateStaff($ok, [...$pw, 'calendar_view' => 'default'], 'provider'));
        $this->assertNull($this->svc->validateStaff($ok, [...$pw, 'calendar_view' => 'table'], 'provider'));
        $this->assertNull($this->svc->validateStaff($ok, [...$pw, 'calendar_view' => ''], 'provider'));
        $this->assertNull($this->svc->validateStaff($ok, [...$pw, 'calendar_view' => null], 'provider'));
        $this->assertSame(
            'The provided calendar view is invalid: month',
            $this->svc->validateStaff($ok, [...$pw, 'calendar_view' => 'month'], 'provider'),
        );

        $owner = $this->makeUser('provider', 'p@x.org');
        $this->makeUser('customer', 'c@x.org');
        $inUse = 'The provided email address is already in use, please use a different one.';
        $this->assertSame($inUse, $this->svc->validateStaff($ok, $pw, 'provider'));
        $this->assertSame($inUse, $this->svc->validateStaff($ok, [], 'provider', $owner->id + 1000));
        $this->assertNull($this->svc->validateStaff($ok, [], 'provider', $owner->id));
        $this->assertNull($this->svc->validateStaff($ok, $pw, 'secretary'));
        $this->assertNull($this->svc->validateStaff([...$ok, 'email' => 'c@x.org'], $pw, 'provider'));
    }

    // ---- persistSettings ----

    public function test_persist_settings_hashes_password_and_syncs_username(): void
    {
        $user = $this->makeUser('provider', 'p@x.org', ['username' => 'before']);

        $this->svc->persistSettings($user, ['username' => 'after', 'password' => 'newpass1', 'calendar_view' => 'table']);

        $user->refresh();
        $setting = UserSetting::query()->find($user->id);
        $this->assertSame('after', $user->username);
        $this->assertSame('after', $setting->username);
        $this->assertSame('table', $setting->calendar_view);
        $this->assertTrue(Hash::check('newpass1', $user->password));
        $this->assertTrue(Hash::check('newpass1', $setting->password));
        $this->assertSame($user->password, $setting->password);
    }

    public function test_persist_settings_updates_users_once_and_hides_secrets_on_model(): void
    {
        $user = $this->makeUser('provider', 'p@x.org', ['username' => 'before']);

        DB::enableQueryLog();
        DB::flushQueryLog();
        $this->svc->persistSettings($user, [
            'username' => 'after',
            'password' => 'newpass1',
            'google_token' => 'secret-token',
            'caldav_password' => 'secret-caldav',
        ]);
        $userUpdates = array_filter(
            DB::getQueryLog(),
            fn (array $q) => str_starts_with(strtolower($q['query']), 'update "users"'),
        );
        DB::disableQueryLog();

        $this->assertCount(1, $userUpdates);

        $serialized = UserSetting::query()->find($user->id)->toArray();
        $this->assertArrayNotHasKey('password', $serialized);
        $this->assertArrayNotHasKey('google_token', $serialized);
        $this->assertArrayNotHasKey('caldav_password', $serialized);
    }

    public function test_persist_settings_without_password_or_username_keeps_existing(): void
    {
        $user = $this->makeUser('provider', 'p@x.org', ['username' => 'keep']);
        UserSetting::query()->create(['user_id' => $user->id, 'username' => 'keep', 'password' => 'oldhash']);

        $this->svc->persistSettings($user, ['password' => '', 'calendar_view' => 'table']);

        $user->refresh();
        $setting = UserSetting::query()->find($user->id);
        $this->assertSame('keep', $user->username);
        $this->assertTrue(Hash::check('secret123', $user->password));
        $this->assertSame('oldhash', $setting->password);
        $this->assertSame('table', $setting->calendar_view);
        $this->assertSame(1, UserSetting::query()->count());
    }

    // ---- encoders ----

    private function fullUser(): User
    {
        return $this->makeUser('provider', 'p@x.org', [
            'first_name' => 'A', 'last_name' => 'B', 'mobile_number' => 'm', 'phone_number' => 'p',
            'address' => 'ad', 'city' => 'c', 'state' => 's', 'zip_code' => 'z', 'notes' => 'n',
            'timezone' => 'Asia/Tokyo', 'language' => 'japanese', 'is_private' => true, 'ldap_dn' => 'cn=a',
            'custom_field_1' => 'c1', 'custom_field_2' => 'c2', 'custom_field_3' => 'c3',
            'custom_field_4' => 'c4', 'custom_field_5' => 'c5',
        ])->fresh();
    }

    public function test_encode_staff_base_and_customer(): void
    {
        $u = $this->fullUser();

        $this->assertSame([
            'id' => $u->id, 'firstName' => 'A', 'lastName' => 'B', 'email' => 'p@x.org',
            'mobile' => 'm', 'phone' => 'p', 'address' => 'ad', 'city' => 'c', 'state' => 's',
            'zip' => 'z', 'notes' => 'n', 'timezone' => 'Asia/Tokyo', 'language' => 'japanese',
            'ldapDn' => 'cn=a',
        ], $this->svc->encodeStaffBase($u));

        $this->assertSame([
            'id' => $u->id, 'firstName' => 'A', 'lastName' => 'B', 'email' => 'p@x.org',
            'phone' => 'p', 'address' => 'ad', 'city' => 'c', 'zip' => 'z', 'notes' => 'n',
            'timezone' => 'Asia/Tokyo', 'language' => 'japanese',
            'customField1' => 'c1', 'customField2' => 'c2', 'customField3' => 'c3',
            'customField4' => 'c4', 'customField5' => 'c5', 'ldapDn' => 'cn=a',
        ], $this->svc->encodeCustomer($u));

        $stringId = new User;
        $stringId->setRawAttributes(['id' => '42']);
        $this->assertSame(42, $this->svc->encodeStaffBase($stringId)['id']);
        $this->assertSame(42, $this->svc->encodeCustomer($stringId)['id']);
    }

    public function test_user_defaults_from_model(): void
    {
        $u = $this->fullUser();

        $this->assertSame([
            'first_name' => 'A', 'last_name' => 'B', 'email' => 'p@x.org',
            'mobile_number' => 'm', 'phone_number' => 'p', 'address' => 'ad', 'city' => 'c', 'state' => 's',
            'zip_code' => 'z', 'notes' => 'n', 'timezone' => 'Asia/Tokyo', 'language' => 'japanese',
            'is_private' => true, 'ldap_dn' => 'cn=a',
            'custom_field_1' => 'c1', 'custom_field_2' => 'c2', 'custom_field_3' => 'c3',
            'custom_field_4' => 'c4', 'custom_field_5' => 'c5',
        ], $this->svc->userDefaultsFromModel($u));
    }

    public function test_encode_staff_settings_base_and_provider_extras(): void
    {
        $s = new UserSetting;
        $s->setRawAttributes([
            'username' => 'u', 'notifications' => 1, 'calendar_view' => 'table',
            'google_sync' => 1, 'google_token' => 'gt', 'google_calendar' => 'gc',
            'caldav_sync' => 0, 'caldav_url' => 'cu', 'caldav_username' => 'cn', 'caldav_password' => 'cp',
            'sync_future_days' => '90', 'sync_past_days' => '30',
            'working_plan' => '{"monday":{"start":"09:00"}}', 'working_plan_exceptions' => '{}',
        ]);

        $base = ['username' => 'u', 'notifications' => true, 'calendarView' => 'table'];
        $this->assertSame($base, $this->svc->encodeStaffSettings($s));
        $this->assertSame($base, $this->svc->encodeStaffSettings($s, false));

        $this->assertSame([...$base,
            'googleSync' => true, 'googleToken' => 'gt', 'googleCalendar' => 'gc',
            'caldavSync' => false, 'caldavUrl' => 'cu', 'caldavUsername' => 'cn', 'caldavPassword' => 'cp',
            'syncFutureDays' => 90, 'syncPastDays' => 30,
            'workingPlan' => ['monday' => ['start' => '09:00']], 'workingPlanExceptions' => [],
        ], $this->svc->encodeStaffSettings($s, true));
    }

    public function test_encode_staff_settings_null_values(): void
    {
        $s = new UserSetting;
        $s->setRawAttributes(['username' => null, 'notifications' => null, 'calendar_view' => null]);

        $this->assertSame([
            'username' => null, 'notifications' => false, 'calendarView' => 'default',
            'googleSync' => null, 'googleToken' => null, 'googleCalendar' => null,
            'caldavSync' => null, 'caldavUrl' => null, 'caldavUsername' => null, 'caldavPassword' => null,
            'syncFutureDays' => null, 'syncPastDays' => null,
            'workingPlan' => null, 'workingPlanExceptions' => null,
        ], $this->svc->encodeStaffSettings($s, true));

        $empty = new UserSetting;
        $empty->setRawAttributes(['working_plan' => '', 'working_plan_exceptions' => '']);
        $encoded = $this->svc->encodeStaffSettings($empty, true);
        $this->assertNull($encoded['workingPlan']);
        $this->assertNull($encoded['workingPlanExceptions']);
    }

    public function test_staff_settings_defaults(): void
    {
        $this->assertSame(
            ['username' => null, 'notifications' => true, 'calendar_view' => 'default'],
            $this->svc->staffSettingsDefaults(null),
        );
        $this->assertSame([
            'username' => null, 'notifications' => true, 'calendar_view' => 'default',
            'google_sync' => false, 'google_token' => null, 'google_calendar' => null,
            'caldav_sync' => false, 'caldav_url' => null, 'caldav_username' => null, 'caldav_password' => null,
            'sync_past_days' => 30, 'sync_future_days' => 90,
            'working_plan' => null, 'working_plan_exceptions' => '{}',
        ], $this->svc->staffSettingsDefaults(null, true));

        $s = new UserSetting;
        $s->setRawAttributes([
            'username' => 'u', 'notifications' => 0, 'calendar_view' => 'table',
            'google_sync' => 1, 'google_token' => 'gt', 'google_calendar' => 'gc',
            'caldav_sync' => 1, 'caldav_url' => 'cu', 'caldav_username' => 'cn', 'caldav_password' => 'cp',
            'sync_past_days' => 7, 'sync_future_days' => 14,
            'working_plan' => '{"a":1}', 'working_plan_exceptions' => '{"b":2}',
        ]);
        $this->assertSame(
            ['username' => 'u', 'notifications' => false, 'calendar_view' => 'table'],
            $this->svc->staffSettingsDefaults($s),
        );
        $this->assertSame([
            'username' => 'u', 'notifications' => false, 'calendar_view' => 'table',
            'google_sync' => true, 'google_token' => 'gt', 'google_calendar' => 'gc',
            'caldav_sync' => true, 'caldav_url' => 'cu', 'caldav_username' => 'cn', 'caldav_password' => 'cp',
            'sync_past_days' => 7, 'sync_future_days' => 14,
            'working_plan' => '{"a":1}', 'working_plan_exceptions' => '{"b":2}',
        ], $this->svc->staffSettingsDefaults($s, true));
    }

    public function test_encode_provider_with_services_and_settings(): void
    {
        $u = $this->fullUser();
        $s1 = Service::query()->create(['name' => 'S1']);
        $s2 = Service::query()->create(['name' => 'S2']);
        $u->services()->attach([$s1->id, $s2->id]);

        $plain = $this->svc->encodeProvider($u->fresh());
        $this->assertSame([
            'id' => $u->id, 'firstName' => 'A', 'lastName' => 'B', 'email' => 'p@x.org',
            'mobile' => 'm', 'phone' => 'p', 'address' => 'ad', 'city' => 'c', 'state' => 's',
            'zip' => 'z', 'notes' => 'n', 'isPrivate' => true, 'ldapDn' => 'cn=a',
            'timezone' => 'Asia/Tokyo', 'language' => 'japanese',
            'services' => [$s1->id, $s2->id],
        ], $plain);

        UserSetting::query()->create(['user_id' => $u->id, 'username' => 'prov', 'notifications' => true]);
        $withSettings = $this->svc->encodeProvider($u->fresh());
        $this->assertSame('prov', $withSettings['settings']['username']);
        $this->assertArrayHasKey('googleSync', $withSettings['settings']);

        $private = new User;
        $private->setRawAttributes(['id' => '9', 'is_private' => 0]);
        $private->setRelation('services', collect());
        $private->setRelation('userSettings', null);
        $encoded = $this->svc->encodeProvider($private);
        $this->assertSame(9, $encoded['id']);
        $this->assertSame(false, $encoded['isPrivate']);
        $this->assertSame([], $encoded['services']);
        $this->assertArrayNotHasKey('settings', $encoded);
    }
}
