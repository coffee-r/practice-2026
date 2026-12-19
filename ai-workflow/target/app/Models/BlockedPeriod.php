<?php

namespace App\Models;

use Illuminate\Database\Eloquent\Model;

class BlockedPeriod extends Model
{
    protected $fillable = [
        'name',
        'start_datetime',
        'end_datetime',
        'notes',
    ];

    /**
     * @return array<string, mixed>
     */
    public function toApiArray(): array
    {
        return [
            'id' => (int) $this->id,
            'name' => $this->name,
            'start' => $this->start_datetime,
            'end' => $this->end_datetime,
            'notes' => $this->notes,
        ];
    }
}
