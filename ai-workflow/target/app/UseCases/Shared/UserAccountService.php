<?php

namespace App\UseCases\Shared;

use App\Models\Setting;
use App\Models\User;
use App\Models\UserSetting;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Hash;

/**
 * @phpstan-type UserFields array{
 *     name?: string,
 *     role?: string,
 *     password?: string,
 *     first_name?: mixed,
 *     last_name?: mixed,
 *     email?: mixed,
 *     mobile_number?: mixed,
 *     phone_number?: mixed,
 *     address?: mixed,
 *     city?: mixed,
 *     state?: mixed,
 *     zip_code?: mixed,
 *     notes?: mixed,
 *     timezone?: mixed,
 *     language?: mixed,
 *     is_private?: mixed,
 *     ldap_dn?: mixed,
 *     custom_field_1?: mixed,
 *     custom_field_2?: mixed,
 *     custom_field_3?: mixed,
 *     custom_field_4?: mixed,
 *     custom_field_5?: mixed,
 * }
 * @phpstan-type DecodedUserFields array{
 *     name: string,
 *     is_private: bool,
 *     role?: string,
 *     password?: string,
 *     first_name?: mixed,
 *     last_name?: mixed,
 *     email?: mixed,
 *     mobile_number?: mixed,
 *     phone_number?: mixed,
 *     address?: mixed,
 *     city?: mixed,
 *     state?: mixed,
 *     zip_code?: mixed,
 *     notes?: mixed,
 *     timezone?: mixed,
 *     language?: mixed,
 *     ldap_dn?: mixed,
 *     custom_field_1?: mixed,
 *     custom_field_2?: mixed,
 *     custom_field_3?: mixed,
 *     custom_field_4?: mixed,
 *     custom_field_5?: mixed,
 * }
 * @phpstan-type UserModelDefaults array{
 *     first_name: ?string,
 *     last_name: ?string,
 *     email: string,
 *     mobile_number: ?string,
 *     phone_number: ?string,
 *     address: ?string,
 *     city: ?string,
 *     state: ?string,
 *     zip_code: ?string,
 *     notes: ?string,
 *     timezone: string,
 *     language: string,
 *     is_private: bool,
 *     ldap_dn: ?string,
 *     custom_field_1: ?string,
 *     custom_field_2: ?string,
 *     custom_field_3: ?string,
 *     custom_field_4: ?string,
 *     custom_field_5: ?string,
 * }
 * @phpstan-type StaffSettings array{
 *     username?: mixed,
 *     password?: mixed,
 *     calendar_view?: mixed,
 *     notifications?: bool,
 *     google_sync?: bool,
 *     google_token?: mixed,
 *     google_calendar?: mixed,
 *     caldav_sync?: bool,
 *     caldav_url?: mixed,
 *     caldav_username?: mixed,
 *     caldav_password?: mixed,
 *     sync_future_days?: mixed,
 *     sync_past_days?: mixed,
 *     working_plan?: mixed,
 *     working_plan_exceptions?: mixed,
 * }
 * @phpstan-type StaffSettingsDefaults array{
 *     username: ?string,
 *     notifications: bool,
 *     calendar_view: string,
 *     google_sync?: bool,
 *     google_token?: ?string,
 *     google_calendar?: ?string,
 *     caldav_sync?: bool,
 *     caldav_url?: ?string,
 *     caldav_username?: ?string,
 *     caldav_password?: ?string,
 *     sync_past_days?: int,
 *     sync_future_days?: int,
 *     working_plan?: ?string,
 *     working_plan_exceptions?: string,
 * }
 * @phpstan-type EncodedStaffBase array{
 *     id: int,
 *     firstName: ?string,
 *     lastName: ?string,
 *     email: string,
 *     mobile: ?string,
 *     phone: ?string,
 *     address: ?string,
 *     city: ?string,
 *     state: ?string,
 *     zip: ?string,
 *     notes: ?string,
 *     timezone: string,
 *     language: string,
 *     ldapDn: ?string,
 * }
 * @phpstan-type EncodedCustomer array{
 *     id: int,
 *     firstName: ?string,
 *     lastName: ?string,
 *     email: string,
 *     phone: ?string,
 *     address: ?string,
 *     city: ?string,
 *     zip: ?string,
 *     notes: ?string,
 *     timezone: string,
 *     language: string,
 *     customField1: ?string,
 *     customField2: ?string,
 *     customField3: ?string,
 *     customField4: ?string,
 *     customField5: ?string,
 *     ldapDn: ?string,
 * }
 * @phpstan-type EncodedStaffSettings array{
 *     username: ?string,
 *     notifications: bool,
 *     calendarView: string,
 *     googleSync?: ?bool,
 *     googleToken?: ?string,
 *     googleCalendar?: ?string,
 *     caldavSync?: bool,
 *     caldavUrl?: ?string,
 *     caldavUsername?: ?string,
 *     caldavPassword?: ?string,
 *     syncFutureDays?: int,
 *     syncPastDays?: int,
 *     workingPlan?: mixed,
 *     workingPlanExceptions?: mixed,
 * }
 * @phpstan-type EncodedProvider array{
 *     id: int,
 *     firstName: ?string,
 *     lastName: ?string,
 *     email: string,
 *     mobile: ?string,
 *     phone: ?string,
 *     address: ?string,
 *     city: ?string,
 *     state: ?string,
 *     zip: ?string,
 *     notes: ?string,
 *     isPrivate: bool,
 *     ldapDn: ?string,
 *     timezone: string,
 *     language: string,
 *     services: list<int>,
 *     settings?: EncodedStaffSettings,
 * }
 */
class UserAccountService
{
    public const int MIN_PASSWORD_LENGTH = 7;

    public const array SORTABLE = [
        'id' => 'id',
        'firstName' => 'first_name',
        'lastName' => 'last_name',
        'email' => 'email',
        'mobile' => 'mobile_number',
        'phone' => 'phone_number',
        'address' => 'address',
        'city' => 'city',
        'state' => 'state',
        'zip' => 'zip_code',
        'notes' => 'notes',
        'timezone' => 'timezone',
        'language' => 'language',
        'isPrivate' => 'is_private',
        'ldapDn' => 'ldap_dn',
        'customField1' => 'custom_field_1',
        'customField2' => 'custom_field_2',
        'customField3' => 'custom_field_3',
        'customField4' => 'custom_field_4',
        'customField5' => 'custom_field_5',
    ];

    /**
     * @return list<string>
     */
    public function searchableColumns(bool $includeStateAndMobile = true): array
    {
        $cols = ['first_name', 'last_name', 'raw:full_name', 'email', 'phone_number', 'address', 'city', 'zip_code', 'notes'];
        if ($includeStateAndMobile) {
            $cols[] = 'mobile_number';
            $cols[] = 'state';
        }

        return $cols;
    }

    /**
     * @param  array<string, mixed>  $data
     * @param  UserFields  $defaults
     * @return DecodedUserFields
     */
    public function decodeUserFields(array $data, array $defaults): array
    {
        $map = [
            'firstName' => 'first_name',
            'lastName' => 'last_name',
            'email' => 'email',
            'mobile' => 'mobile_number',
            'phone' => 'phone_number',
            'address' => 'address',
            'city' => 'city',
            'state' => 'state',
            'zip' => 'zip_code',
            'notes' => 'notes',
            'timezone' => 'timezone',
            'language' => 'language',
            'isPrivate' => 'is_private',
            'ldapDn' => 'ldap_dn',
            'customField1' => 'custom_field_1',
            'customField2' => 'custom_field_2',
            'customField3' => 'custom_field_3',
            'customField4' => 'custom_field_4',
            'customField5' => 'custom_field_5',
        ];

        $result = $defaults;
        foreach ($map as $apiKey => $dbKey) {
            if (array_key_exists($apiKey, $data)) {
                $result[$dbKey] = $data[$apiKey];
            }
        }

        $first = is_string($result['first_name'] ?? null) ? $result['first_name'] : '';
        $last = is_string($result['last_name'] ?? null) ? $result['last_name'] : '';
        $result['name'] = trim($first . ' ' . $last) ?: 'User';
        $result['is_private'] = (bool) ($result['is_private'] ?? false);

        return $result;
    }

    /**
     * @param  array<string, mixed>  $data
     * @param  StaffSettings  $defaults
     * @return StaffSettings
     */
    public function decodeSettings(array $data, array $defaults): array
    {
        $input = is_array($data['settings'] ?? null) ? $data['settings'] : [];
        $result = $defaults;

        $simple = [
            'username' => 'username',
            'password' => 'password',
            'calendarView' => 'calendar_view',
            'googleToken' => 'google_token',
            'googleCalendar' => 'google_calendar',
            'caldavUrl' => 'caldav_url',
            'caldavUsername' => 'caldav_username',
            'caldavPassword' => 'caldav_password',
            'syncFutureDays' => 'sync_future_days',
            'syncPastDays' => 'sync_past_days',
        ];
        foreach ($simple as $apiKey => $dbKey) {
            if (array_key_exists($apiKey, $input)) {
                $result[$dbKey] = $input[$apiKey];
            }
        }

        foreach (['notifications' => 'notifications', 'googleSync' => 'google_sync', 'caldavSync' => 'caldav_sync'] as $apiKey => $dbKey) {
            if (array_key_exists($apiKey, $input)) {
                $result[$dbKey] = filter_var($input[$apiKey], FILTER_VALIDATE_BOOLEAN);
            }
        }

        foreach (['workingPlan' => 'working_plan', 'workingPlanExceptions' => 'working_plan_exceptions'] as $apiKey => $dbKey) {
            if (array_key_exists($apiKey, $input)) {
                $result[$dbKey] = json_encode($input[$apiKey]);
            }
        }

        return $result;
    }

    /**
     * @param  UserFields  $fields
     */
    public function validateCustomer(array $fields, ?int $ignoreId = null): ?string
    {
        $checks = [
            'require_first_name' => 'first_name',
            'require_last_name' => 'last_name',
            'require_email' => 'email',
            'require_phone_number' => 'phone_number',
            'require_address' => 'address',
            'require_city' => 'city',
            'require_zip_code' => 'zip_code',
        ];

        $settingsMap = Setting::query()
            ->whereIn('name', array_keys($checks))
            ->pluck('value', 'name');

        foreach ($checks as $settingKey => $fieldKey) {
            $required = filter_var($settingsMap[$settingKey] ?? '0', FILTER_VALIDATE_BOOLEAN);
            if ($required && empty($fields[$fieldKey])) {
                return 'Not all required fields are provided.';
            }
        }

        $email = $fields['email'] ?? null;
        if (is_string($email) && $email !== '') {
            if (! filter_var($email, FILTER_VALIDATE_EMAIL)) {
                return 'Invalid email address provided: ' . $email;
            }
            if ($this->emailInUse($email, 'customer', $ignoreId)) {
                return 'The provided email address is already in use, please use a different one.';
            }
        }

        return null;
    }

    /**
     * @param  UserFields  $fields
     * @param  StaffSettings  $settings
     */
    public function validateStaff(array $fields, array $settings, string $role, ?int $ignoreId = null): ?string
    {
        if (empty($fields['first_name']) || empty($fields['last_name']) || empty($fields['email'])) {
            return 'Not all required fields are provided.';
        }

        $email = $fields['email'];
        if (! is_string($email)) {
            return 'Invalid email address provided: ';
        }

        if (! filter_var($email, FILTER_VALIDATE_EMAIL)) {
            return 'Invalid email address provided: ' . $email;
        }

        $username = $settings['username'] ?? null;
        if (is_string($username) && $username !== '') {
            $exists = UserSetting::query()
                ->where('username', $username)
                ->when($ignoreId !== null, fn ($q) => $q->where('user_id', '!=', $ignoreId))
                ->exists();
            if ($exists) {
                return 'The provided username is already in use, please use a different one.';
            }
        }

        $password = $settings['password'] ?? null;
        if (is_string($password) && $password !== '') {
            if (strlen($password) < self::MIN_PASSWORD_LENGTH) {
                return "The {$role} password must be at least " . self::MIN_PASSWORD_LENGTH . ' characters long.';
            }
        } elseif ($ignoreId === null) {
            return "The {$role} password cannot be empty when inserting a new record.";
        }

        $calendarView = $settings['calendar_view'] ?? null;
        if (is_string($calendarView) && $calendarView !== '' && ! in_array($calendarView, ['default', 'table'], true)) {
            return 'The provided calendar view is invalid: ' . $calendarView;
        }

        if ($this->emailInUse($email, $role, $ignoreId)) {
            return 'The provided email address is already in use, please use a different one.';
        }

        return null;
    }

    /**
     * @param  StaffSettings  $settings
     */
    public function persistSettings(User $user, array $settings): void
    {
        $payload = $settings;
        $userUpdates = [];

        if (! empty($payload['password']) && is_string($payload['password'])) {
            $hashed = Hash::make($payload['password']);
            $payload['password'] = $hashed;
            $userUpdates['password'] = $hashed;
        } else {
            unset($payload['password']);
        }

        if (array_key_exists('username', $payload)) {
            $userUpdates['username'] = $payload['username'];
        }

        DB::transaction(function () use ($user, $userUpdates, $payload): void {
            if ($userUpdates !== []) {
                $user->forceFill($userUpdates)->save();
            }

            UserSetting::query()->updateOrCreate(
                ['user_id' => $user->id],
                $payload,
            );
        });
    }

    /**
     * @return EncodedStaffBase
     */
    public function encodeStaffBase(User $user): array
    {
        return [
            'id' => (int) $user->id,
            'firstName' => $user->first_name,
            'lastName' => $user->last_name,
            'email' => $user->email,
            'mobile' => $user->mobile_number,
            'phone' => $user->phone_number,
            'address' => $user->address,
            'city' => $user->city,
            'state' => $user->state,
            'zip' => $user->zip_code,
            'notes' => $user->notes,
            'timezone' => $user->timezone,
            'language' => $user->language,
            'ldapDn' => $user->ldap_dn,
        ];
    }

    /**
     * @return EncodedCustomer
     */
    public function encodeCustomer(User $user): array
    {
        return [
            'id' => (int) $user->id,
            'firstName' => $user->first_name,
            'lastName' => $user->last_name,
            'email' => $user->email,
            'phone' => $user->phone_number,
            'address' => $user->address,
            'city' => $user->city,
            'zip' => $user->zip_code,
            'notes' => $user->notes,
            'timezone' => $user->timezone,
            'language' => $user->language,
            'customField1' => $user->custom_field_1,
            'customField2' => $user->custom_field_2,
            'customField3' => $user->custom_field_3,
            'customField4' => $user->custom_field_4,
            'customField5' => $user->custom_field_5,
            'ldapDn' => $user->ldap_dn,
        ];
    }

    /**
     * @return EncodedStaffSettings
     */
    public function encodeStaffSettings(UserSetting $s, bool $providerExtras = false): array
    {
        $base = [
            'username' => $s->username,
            'notifications' => (bool) $s->notifications,
            'calendarView' => $s->calendar_view ?? 'default',
        ];

        if (! $providerExtras) {
            return $base;
        }

        return array_merge($base, [
            'googleSync' => $s->google_sync !== null ? (bool) $s->google_sync : null,
            'googleToken' => $s->google_token,
            'googleCalendar' => $s->google_calendar,
            'caldavSync' => $s->caldav_sync,
            'caldavUrl' => $s->caldav_url,
            'caldavUsername' => $s->caldav_username,
            'caldavPassword' => $s->caldav_password,
            'syncFutureDays' => $s->sync_future_days,
            'syncPastDays' => $s->sync_past_days,
            'workingPlan' => $s->working_plan ? json_decode($s->working_plan, true) : null,
            'workingPlanExceptions' => $s->working_plan_exceptions ? json_decode($s->working_plan_exceptions, true) : null,
        ]);
    }

    /**
     * @return UserModelDefaults
     */
    public function userDefaultsFromModel(User $user): array
    {
        return [
            'first_name' => $user->first_name,
            'last_name' => $user->last_name,
            'email' => $user->email,
            'mobile_number' => $user->mobile_number,
            'phone_number' => $user->phone_number,
            'address' => $user->address,
            'city' => $user->city,
            'state' => $user->state,
            'zip_code' => $user->zip_code,
            'notes' => $user->notes,
            'timezone' => $user->timezone,
            'language' => $user->language,
            'is_private' => $user->is_private,
            'ldap_dn' => $user->ldap_dn,
            'custom_field_1' => $user->custom_field_1,
            'custom_field_2' => $user->custom_field_2,
            'custom_field_3' => $user->custom_field_3,
            'custom_field_4' => $user->custom_field_4,
            'custom_field_5' => $user->custom_field_5,
        ];
    }

    /**
     * @return StaffSettingsDefaults
     */
    public function staffSettingsDefaults(?UserSetting $s, bool $isProvider = false): array
    {
        $base = [
            'username' => $s?->username,
            'notifications' => $s->notifications ?? true,
            'calendar_view' => $s->calendar_view ?? 'default',
        ];

        if (! $isProvider) {
            return $base;
        }

        return array_merge($base, [
            'google_sync' => $s->google_sync ?? false,
            'google_token' => $s?->google_token,
            'google_calendar' => $s?->google_calendar,
            'caldav_sync' => $s->caldav_sync ?? false,
            'caldav_url' => $s?->caldav_url,
            'caldav_username' => $s?->caldav_username,
            'caldav_password' => $s?->caldav_password,
            'sync_past_days' => $s->sync_past_days ?? 30,
            'sync_future_days' => $s->sync_future_days ?? 90,
            'working_plan' => $s?->working_plan,
            'working_plan_exceptions' => $s->working_plan_exceptions ?? '{}',
        ]);
    }

    /**
     * @return EncodedProvider
     */
    public function encodeProvider(User $user): array
    {
        $encoded = [
            'id' => (int) $user->id,
            'firstName' => $user->first_name,
            'lastName' => $user->last_name,
            'email' => $user->email,
            'mobile' => $user->mobile_number,
            'phone' => $user->phone_number,
            'address' => $user->address,
            'city' => $user->city,
            'state' => $user->state,
            'zip' => $user->zip_code,
            'notes' => $user->notes,
            'isPrivate' => (bool) $user->is_private,
            'ldapDn' => $user->ldap_dn,
            'timezone' => $user->timezone,
            'language' => $user->language,
            'services' => $user->services->pluck('id')->map(fn ($v) => (int) $v)->values()->all(),
        ];

        if ($user->userSettings !== null) {
            $encoded['settings'] = $this->encodeStaffSettings($user->userSettings, true);
        }

        return $encoded;
    }

    private function emailInUse(string $email, string $role, ?int $ignoreId): bool
    {
        return User::query()
            ->where('role', $role)
            ->where('email', $email)
            ->when($ignoreId !== null, fn ($q) => $q->where('id', '!=', $ignoreId))
            ->exists();
    }
}
