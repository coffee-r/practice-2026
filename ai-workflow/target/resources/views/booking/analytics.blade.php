@if ($googleAnalyticsCode)
    <script async src="https://www.googletagmanager.com/gtag/js?id={{ urlencode($googleAnalyticsCode) }}"></script>
    <script>
        window.dataLayer = window.dataLayer || [];
        function gtag() { dataLayer.push(arguments); }
        gtag('js', new Date());
        gtag('config', @json($googleAnalyticsCode));
    </script>
@endif
@if ($matomoAnalyticsUrl && $matomoAnalyticsSiteId)
    <script>
        var _paq = window._paq = window._paq || [];
        _paq.push(['trackPageView']);
        _paq.push(['enableLinkTracking']);
        (function () {
            var u = @json(rtrim($matomoAnalyticsUrl, '/') . '/');
            _paq.push(['setTrackerUrl', u + 'matomo.php']);
            _paq.push(['setSiteId', @json($matomoAnalyticsSiteId)]);
            var d = document, g = d.createElement('script'), s = d.getElementsByTagName('script')[0];
            g.async = true; g.src = u + 'matomo.js'; s.parentNode.insertBefore(g, s);
        })();
    </script>
@endif
