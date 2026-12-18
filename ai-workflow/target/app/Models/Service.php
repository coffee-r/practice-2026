<?php

namespace App\Models;

use Illuminate\Database\Eloquent\Model;
use Illuminate\Database\Eloquent\Relations\BelongsTo;

class Service extends Model
{
    protected $fillable = [
        'name',
        'duration',
        'price',
        'currency',
        'description',
        'location',
        'color',
        'slot_interval',
        'attendants_number',
        'is_private',
        'service_category_id',
    ];

    protected function casts(): array
    {
        return [
            'duration' => 'integer',
            'price' => 'float',
            'slot_interval' => 'integer',
            'attendants_number' => 'integer',
            'is_private' => 'boolean',
            'service_category_id' => 'integer',
        ];
    }

    public function category(): BelongsTo
    {
        return $this->belongsTo(ServiceCategory::class, 'service_category_id');
    }

    /**
     * @return array<string, mixed>
     */
    public function toApiArray(): array
    {
        return [
            'id' => (int) $this->id,
            'name' => $this->name,
            'duration' => (int) $this->duration,
            'price' => (float) $this->price,
            'currency' => $this->currency,
            'description' => $this->description,
            'location' => $this->location,
            'slotInterval' => (int) $this->slot_interval,
            'attendantsNumber' => (int) $this->attendants_number,
            'isPrivate' => (bool) $this->is_private,
            'serviceCategoryId' => $this->service_category_id !== null ? (int) $this->service_category_id : null,
        ];
    }
}
