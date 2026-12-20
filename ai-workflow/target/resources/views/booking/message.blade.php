<!doctype html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>{{ $title }}</title>
    @if ($companyColor)
        <style>:root { --company-color: {{ $companyColor }}; }</style>
    @endif
</head>
<body>
<div id="message-frame" class="text-center">
    <div class="mb-5">
        <h4 class="mb-5">{{ $title }}</h4>
        <p>{{ $text }}</p>
    </div>

    @if ($displayLoginButton)
        <a href="{{ url('/login') }}">Backend Section</a>
    @endif
</div>
@include('booking.analytics')
</body>
</html>
