<?php

namespace Database\Seeders;

use App\Models\Service;
use App\Models\Setting;
use App\Models\User;
use App\Models\UserSetting;
use Illuminate\Database\Seeder;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Hash;

class DatabaseSeeder extends Seeder
{
    public function run(): void
    {
        $settingsRows = json_decode(
            file_get_contents(database_path('seeders/legacy_settings.json')),
            true,
        ) ?: [];

        $companyWorkingPlan = null;
        foreach ($settingsRows as $row) {
            Setting::query()->create([
                'name' => $row['name'],
                'value' => $row['value'],
            ]);
            if ($row['name'] === 'company_working_plan') {
                $companyWorkingPlan = $row['value'];
            }
        }

        // 1. Admin (id=1)
        $adminPass = Hash::make('administrator');
        $admin = User::query()->create([
            'id' => 1,
            'name' => 'John Doe',
            'first_name' => 'John',
            'last_name' => 'Doe',
            'username' => 'administrator',
            'email' => 'john@example.org',
            'phone_number' => '+10000000000',
            'timezone' => 'UTC',
            'language' => 'english',
            'password' => $adminPass,
            'role' => 'admin',
        ]);
        UserSetting::query()->create([
            'user_id' => $admin->id,
            'username' => 'administrator',
            'password' => $adminPass,
            'notifications' => true,
            'calendar_view' => 'default',
        ]);

        // 2. Service (id=1)
        $service = Service::query()->create([
            'id' => 1,
            'name' => 'Service',
            'duration' => 30,
            'price' => 0,
            'currency' => '',
            'description' => null,
            'location' => null,
            'color' => '#7cbae8',
            'slot_interval' => 15,
            'attendants_number' => 1,
            'is_private' => false,
            'service_category_id' => null,
        ]);

        // 3. Provider (id=2)
        $providerPass = Hash::make('janedoe-pass');
        $provider = User::query()->create([
            'id' => 2,
            'name' => 'Jane Doe',
            'first_name' => 'Jane',
            'last_name' => 'Doe',
            'username' => 'janedoe',
            'email' => 'jane@example.org',
            'phone_number' => '+10000000000',
            'timezone' => 'UTC',
            'language' => 'english',
            'is_private' => false,
            'password' => $providerPass,
            'role' => 'provider',
        ]);
        UserSetting::query()->create([
            'user_id' => $provider->id,
            'username' => 'janedoe',
            'password' => $providerPass,
            'working_plan' => $companyWorkingPlan,
            'working_plan_exceptions' => '{}',
            'notifications' => true,
            'google_sync' => false,
            'sync_past_days' => 30,
            'sync_future_days' => 90,
            'calendar_view' => 'default',
        ]);
        $provider->services()->sync([$service->id]);

        // 4. Customer (id=3)
        User::query()->create([
            'id' => 3,
            'name' => 'James Doe',
            'first_name' => 'James',
            'last_name' => 'Doe',
            'username' => null,
            'email' => 'james@example.org',
            'phone_number' => '+10000000000',
            'timezone' => 'UTC',
            'language' => 'english',
            'password' => Hash::make('customer-unused'),
            'role' => 'customer',
        ]);

        if (DB::getDriverName() === 'pgsql') {
            foreach (['users', 'services', 'settings'] as $table) {
                DB::statement("SELECT setval(pg_get_serial_sequence('{$table}', 'id'), COALESCE((SELECT MAX(id) FROM {$table}), 1))");
            }
        }
    }
}
