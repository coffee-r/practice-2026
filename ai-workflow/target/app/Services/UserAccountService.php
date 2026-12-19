<?php

namespace App\Services;

use App\Models\Setting;
use App\Models\User;
use App\Models\UserSetting;
use Illuminate\Support\Facades\Hash;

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
     * @return array<int, string>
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
     * @param  array<string, mixed>  $defaults
     * @return array<string, mixed>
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

        $first = $result['first_name'] ?? '';
        $last = $result['last_name'] ?? '';
        $result['name'] = trim($first . ' ' . $last) ?: 'User';
        $result['is_private'] = (bool) ($result['is_private'] ?? false);

        return $result;
    }

    /**
     * @param  array<string, mixed>  $data
     * @param  array<string, mixed>  $defaults
     * @return array<string, mixed>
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
     * @param  array<string, mixed>  $fields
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
     * @param  array<string, mixed>  $fields
     * @param  array<string, mixed>  $settings
     */
    public function validateStaff(array $fields, array $settings, string $role, ?int $ignoreId = null): ?string
    {
        if (empty($fields['first_name']) || empty($fields['last_name']) || empty($fields['email'])) {
            return 'Not all required fields are provided.';
        }

        if (! filter_var($fields['email'], FILTER_VALIDATE_EMAIL)) {
            return 'Invalid email address provided: ' . $fields['email'];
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

        if ($this->emailInUse($fields['email'], $role, $ignoreId)) {
            return 'The provided email address is already in use, please use a different one.';
        }

        return null;
    }

    /**
     * @param  array<string, mixed>  $settings
     */
    public function persistSettings(User $user, array $settings): void
    {
        $payload = $settings;
        if (! empty($payload['password'])) {
            $hashed = Hash::make((string) $payload['password']);
            $payload['password'] = $hashed;
            $user->forceFill(['password' => $hashed])->save();
        } else {
            unset($payload['password']);
        }

        if (array_key_exists('username', $payload)) {
            $user->forceFill(['username' => $payload['username']])->save();
        }

        UserSetting::query()->updateOrCreate(
            ['user_id' => $user->id],
            $payload,
        );
    }

    /**
     * @return array<string, mixed>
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
     * @return array<string, mixed>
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
     * @return array<string, mixed>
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
            'caldavSync' => $s->caldav_sync !== null ? (bool) $s->caldav_sync : null,
            'caldavUrl' => $s->caldav_url,
            'caldavUsername' => $s->caldav_username,
            'caldavPassword' => $s->caldav_password,
            'syncFutureDays' => $s->sync_future_days !== null ? (int) $s->sync_future_days : null,
            'syncPastDays' => $s->sync_past_days !== null ? (int) $s->sync_past_days : null,
            'workingPlan' => $s->working_plan ? json_decode($s->working_plan, true) : null,
            'workingPlanExceptions' => $s->working_plan_exceptions ? json_decode($s->working_plan_exceptions, true) : null,
        ]);
    }

    /**
     * @return array<string, mixed>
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
     * @return array<string, mixed>
     */
    public function staffSettingsDefaults(?UserSetting $s, bool $isProvider = false): array
    {
        $base = [
            'username' => $s?->username,
            'notifications' => $s?->notifications ?? true,
            'calendar_view' => $s?->calendar_view ?? 'default',
        ];

        if (! $isProvider) {
            return $base;
        }

        return array_merge($base, [
            'google_sync' => $s?->google_sync ?? false,
            'google_token' => $s?->google_token,
            'google_calendar' => $s?->google_calendar,
            'caldav_sync' => $s?->caldav_sync ?? false,
            'caldav_url' => $s?->caldav_url,
            'caldav_username' => $s?->caldav_username,
            'caldav_password' => $s?->caldav_password,
            'sync_past_days' => $s?->sync_past_days ?? 30,
            'sync_future_days' => $s?->sync_future_days ?? 90,
            'working_plan' => $s?->working_plan,
            'working_plan_exceptions' => $s?->working_plan_exceptions ?? '{}',
        ]);
    }

    /**
     * @return array<string, mixed>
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
