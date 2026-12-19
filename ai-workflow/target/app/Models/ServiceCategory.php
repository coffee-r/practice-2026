<?php

namespace App\Models;

use Illuminate\Database\Eloquent\Model;

/**
 * @property int $id
 * @property string $name
 * @property ?string $description
 */
class ServiceCategory extends Model
{
    protected $fillable = [
        'name',
        'description',
    ];

    /**
     * @return array{id: int, name: string, description: ?string}
     */
    public function toApiArray(): array
    {
        return [
            'id' => (int) $this->id,
            'name' => $this->name,
            'description' => $this->description,
        ];
    }
}
