# legacy（Easy!Appointments 1.6.1, CodeIgniter 3）の実行環境。ソースは ./legacy をマウントする（リポジトリには入れない）。
FROM php:8.2-apache

COPY --from=mlocati/php-extension-installer /usr/bin/install-php-extensions /usr/local/bin/

RUN install-php-extensions mysqli gd intl zip curl mbstring pcov \
    && a2enmod rewrite \
    # カバレッジは変異用の legacy だけが有効にする（scripts/legacy_mutate.py。既定は無効）
    && echo 'pcov.enabled=0' > /usr/local/etc/php/conf.d/zz-pcov.ini

# 採取の「今」を固定する（DEV_GUIDELINE: コンテナでシステム時刻を固定）。時刻は環境変数 FAKETIME で渡す
# （docker-compose.yml が data/contracts/clock.env の日時から作る）。FAKETIME がなければ実時刻のまま。
# 単調時計は本物のままにして、待ちやタイムアウトが止まらないようにする。
RUN apt-get update && apt-get install -y --no-install-recommends libfaketime \
    && rm -rf /var/lib/apt/lists/* \
    && ln -s "$(dpkg -L libfaketime | grep '/libfaketime\.so\.1$')" /usr/local/lib/libfaketime.so.1
ENV LD_PRELOAD=/usr/local/lib/libfaketime.so.1 \
    FAKETIME_DONT_FAKE_MONOTONIC=1

WORKDIR /var/www/html
