<?php

namespace App\Models;

use Illuminate\Database\Eloquent\Model;

class Webhook extends Model
{
    protected $fillable = [
        'name',
        'url',
        'actions',
        'secret_header',
        'secret_token',
        'is_ssl_verified',
        'notes',
    ];

    protected function casts(): array
    {
        return [
            'is_ssl_verified' => 'boolean',
        ];
    }

    /**
     * @return array<string, mixed>
     */
    public function toApiArray(): array
    {
        return [
            'id' => (int) $this->id,
            'name' => $this->name,
            'url' => $this->url,
            'actions' => $this->actions,
            'secretHeader' => $this->secret_header,
            'secretToken' => $this->secret_token,
            'isSslVerified' => (bool) $this->is_ssl_verified,
            'notes' => $this->notes,
        ];
    }
}
