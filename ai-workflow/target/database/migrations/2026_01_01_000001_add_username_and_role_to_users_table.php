<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        Schema::table('users', function (Blueprint $table): void {
            $table->string('username')->nullable()->unique()->after('name');
            $table->string('role')->default('customer')->after('password');
            $table->string('first_name', 256)->nullable();
            $table->string('last_name', 512)->nullable();
            $table->string('mobile_number', 128)->nullable();
            $table->string('phone_number', 128)->nullable();
            $table->string('address', 256)->nullable();
            $table->string('city', 256)->nullable();
            $table->string('state', 128)->nullable();
            $table->string('zip_code', 64)->nullable();
            $table->text('notes')->nullable();
            $table->string('timezone', 256)->default('UTC');
            $table->string('language', 256)->default('english');
            $table->text('custom_field_1')->nullable();
            $table->text('custom_field_2')->nullable();
            $table->text('custom_field_3')->nullable();
            $table->text('custom_field_4')->nullable();
            $table->text('custom_field_5')->nullable();
            $table->boolean('is_private')->default(false);
            $table->text('ldap_dn')->nullable();
        });

        Schema::create('user_settings', function (Blueprint $table): void {
            $table->foreignId('user_id')->primary()->constrained('users')->cascadeOnDelete();
            $table->string('username', 256)->nullable()->unique();
            $table->string('password', 512)->nullable();
            $table->text('working_plan')->nullable();
            $table->text('working_plan_exceptions')->nullable();
            $table->boolean('notifications')->nullable();
            $table->boolean('google_sync')->nullable();
            $table->text('google_token')->nullable();
            $table->string('google_calendar', 128)->nullable();
            $table->boolean('caldav_sync')->default(false);
            $table->string('caldav_url', 512)->nullable();
            $table->string('caldav_username', 256)->nullable();
            $table->string('caldav_password', 256)->nullable();
            $table->integer('sync_past_days')->default(30);
            $table->integer('sync_future_days')->default(90);
            $table->string('calendar_view', 32)->default('default');
        });
    }

    public function down(): void
    {
        Schema::dropIfExists('user_settings');

        Schema::table('users', function (Blueprint $table): void {
            $table->dropColumn([
                'username', 'role', 'first_name', 'last_name', 'mobile_number', 'phone_number',
                'address', 'city', 'state', 'zip_code', 'notes', 'timezone', 'language',
                'custom_field_1', 'custom_field_2', 'custom_field_3', 'custom_field_4', 'custom_field_5',
                'is_private', 'ldap_dn',
            ]);
        });
    }
};
