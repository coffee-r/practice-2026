# legacy（Easy!Appointments 1.6.1, CodeIgniter 3）の実行環境。ソースは ./legacy をマウントする（リポジトリには入れない）。
FROM php:8.2-apache

COPY --from=mlocati/php-extension-installer /usr/bin/install-php-extensions /usr/local/bin/

RUN install-php-extensions mysqli gd intl zip curl mbstring \
    && a2enmod rewrite

WORKDIR /var/www/html
