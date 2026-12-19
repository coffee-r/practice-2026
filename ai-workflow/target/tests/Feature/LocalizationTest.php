<?php

namespace Tests\Feature;

use Tests\TestCase;

class LocalizationTest extends TestCase
{
    public function test_changes_language_and_stores_it_in_session(): void
    {
        $this->postJson('/localization/change_language', ['language' => 'japanese'])
            ->assertOk()
            ->assertExactJson(['success' => true])
            ->assertSessionHas('language', 'japanese');
    }

    public function test_sanitizes_language_before_lookup(): void
    {
        $this->postJson('/localization/change_language', ['language' => '../portuguese-br'])
            ->assertOk()
            ->assertSessionHas('language', 'portuguese-br');
    }

    public function test_reads_language_from_query_string(): void
    {
        $this->postJson('/localization/change_language?language=french')
            ->assertOk()
            ->assertSessionHas('language', 'french');
    }

    public function test_invalid_input_is_400(): void
    {
        $cases = [
            [[], "Request parameter 'language' is required and cannot be empty."],
            [['language' => ''], "Request parameter 'language' is required and cannot be empty."],
            [['language' => 123], "Request parameter 'language' must be of type string."],
            [['language' => ['english']], "Request parameter 'language' must be of type string."],
            [['language' => '0'], 'Invalid language parameter.'],
        ];
        foreach ($cases as [$body, $message]) {
            $this->postJson('/localization/change_language', $body)
                ->assertStatus(400)
                ->assertExactJson(['success' => false, 'message' => $message]);
        }
    }

    public function test_unknown_language_is_500_like_legacy(): void
    {
        foreach (['klingon', 'English', '!!!'] as $language) {
            $this->postJson('/localization/change_language', ['language' => $language])
                ->assertStatus(500)
                ->assertExactJson(['success' => false, 'message' => 'Translations for the given language does not exist.'])
                ->assertSessionMissing('language');
        }
    }

    public function test_get_is_405_with_allow_header(): void
    {
        $this->getJson('/localization/change_language?language=english')
            ->assertStatus(405)
            ->assertHeader('Allow', 'POST')
            ->assertExactJson([
                'success' => false,
                'message' => 'The GET method is not supported for route localization/change_language. Supported methods: POST.',
            ]);
    }

    public function test_csrf_token_is_not_required(): void
    {
        $this->post('/localization/change_language', ['language' => 'english'])
            ->assertOk();
    }
}
