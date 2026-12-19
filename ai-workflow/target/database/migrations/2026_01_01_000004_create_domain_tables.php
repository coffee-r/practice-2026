<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        Schema::create('services_providers', function (Blueprint $table): void {
            $table->foreignId('user_id')->constrained('users')->cascadeOnDelete();
            $table->foreignId('service_id')->constrained('services')->cascadeOnDelete();
            $table->primary(['user_id', 'service_id']);
        });

        Schema::create('secretaries_providers', function (Blueprint $table): void {
            $table->foreignId('secretary_id')->constrained('users')->cascadeOnDelete();
            $table->foreignId('provider_id')->constrained('users')->cascadeOnDelete();
            $table->primary(['secretary_id', 'provider_id']);
        });

        Schema::create('settings', function (Blueprint $table): void {
            $table->id();
            $table->string('name', 512)->unique();
            $table->text('value')->nullable();
            $table->timestamps();
        });

        Schema::create('blocked_periods', function (Blueprint $table): void {
            $table->id();
            $table->string('name', 256)->nullable();
            $table->dateTime('start_datetime')->nullable();
            $table->dateTime('end_datetime')->nullable();
            $table->text('notes')->nullable();
            $table->timestamps();
        });

        Schema::create('webhooks', function (Blueprint $table): void {
            $table->id();
            $table->string('name', 256)->nullable();
            $table->text('url')->nullable();
            $table->text('actions')->nullable();
            $table->string('secret_header', 256)->nullable()->default('X-Ea-Token');
            $table->string('secret_token', 512)->nullable();
            $table->boolean('is_ssl_verified')->default(true);
            $table->text('notes')->nullable();
            $table->timestamps();
        });

        Schema::create('working_plan_exceptions', function (Blueprint $table): void {
            $table->id();
            $table->date('start_date')->index();
            $table->date('end_date')->index();
            $table->time('start_time')->nullable();
            $table->time('end_time')->nullable();
            $table->text('breaks')->nullable();
            $table->foreignId('provider_id')->constrained('users')->cascadeOnDelete();
            $table->timestamps();
        });

        Schema::create('appointments', function (Blueprint $table): void {
            $table->id();
            $table->dateTime('book_datetime')->nullable();
            $table->dateTime('start_datetime')->nullable();
            $table->dateTime('end_datetime')->nullable();
            $table->text('location')->nullable();
            $table->text('meeting_link')->nullable();
            $table->text('notes')->nullable();
            $table->text('hash')->nullable();
            $table->string('color', 256)->nullable()->default('#7cbae8');
            $table->string('status', 512)->nullable()->default('');
            $table->boolean('is_unavailability')->default(false);
            $table->foreignId('provider_id')->nullable()->constrained('users')->cascadeOnDelete();
            $table->foreignId('customer_id')->nullable()->constrained('users')->cascadeOnDelete();
            $table->foreignId('service_id')->nullable()->constrained('services')->cascadeOnDelete();
            $table->text('id_google_calendar')->nullable();
            $table->text('id_caldav_calendar')->nullable();
            $table->timestamps();
        });
    }

    public function down(): void
    {
        Schema::dropIfExists('appointments');
        Schema::dropIfExists('working_plan_exceptions');
        Schema::dropIfExists('webhooks');
        Schema::dropIfExists('blocked_periods');
        Schema::dropIfExists('settings');
        Schema::dropIfExists('secretaries_providers');
        Schema::dropIfExists('services_providers');
    }
};
