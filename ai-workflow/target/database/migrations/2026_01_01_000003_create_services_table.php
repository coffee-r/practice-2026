<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        Schema::create('services', function (Blueprint $table): void {
            $table->id();
            $table->string('name');
            $table->integer('duration')->default(30);
            $table->decimal('price', 10, 2)->default(0);
            $table->string('currency', 32)->nullable();
            $table->text('description')->nullable();
            $table->string('location')->nullable();
            $table->string('color', 32)->default('#7cbae8');
            $table->integer('slot_interval')->default(15);
            $table->integer('attendants_number')->default(1);
            $table->boolean('is_private')->default(false);
            $table->foreignId('service_category_id')
                ->nullable()
                ->constrained('service_categories')
                ->nullOnDelete();
            $table->timestamps();
        });
    }

    public function down(): void
    {
        Schema::dropIfExists('services');
    }
};
