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
        // 型は casts() に任せる（主キーは Eloquent が int にする）。
        return [
            'id' => $this->id,
            'name' => $this->name,
            'duration' => $this->duration,
            'price' => $this->price,
            'currency' => $this->currency,
            'description' => $this->description,
            'location' => $this->location,
            'slotInterval' => $this->slot_interval,
            'attendantsNumber' => $this->attendants_number,
            'isPrivate' => $this->is_private,
            'serviceCategoryId' => $this->service_category_id,
        ];
    }
}
