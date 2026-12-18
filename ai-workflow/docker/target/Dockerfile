FROM php:8.5-fpm

COPY --from=mlocati/php-extension-installer /usr/bin/install-php-extensions /usr/local/bin/

RUN apt-get update && apt-get install -y --no-install-recommends git unzip curl \
    && rm -rf /var/lib/apt/lists/* \
    && install-php-extensions pdo_pgsql pgsql pcov intl zip bcmath @composer

RUN { \
    echo "pcov.enabled=1"; \
    echo "pcov.directory=/var/www/html/app"; \
    } > /usr/local/etc/php/conf.d/pcov.ini

WORKDIR /var/www/html
EXPOSE 8000
CMD ["php", "artisan", "serve", "--host=0.0.0.0", "--port=8000"]
