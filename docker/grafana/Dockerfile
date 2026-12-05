FROM grafana/grafana@sha256:81556409ba48b2b922e0adb69a2511337d8ba7578f11962eefa6149a2d815101
USER root
RUN test -d /usr/share/grafana/data/plugins-bundled/grafana-postgresql-datasource && rm -rf /usr/share/grafana/data/plugins-bundled/grafana-postgresql-datasource && test ! -e /usr/share/grafana/data/plugins-bundled/grafana-postgresql-datasource
RUN test -d /usr/share/grafana/data/plugins-bundled/grafana-pyroscope-datasource && rm -rf /usr/share/grafana/data/plugins-bundled/grafana-pyroscope-datasource && test ! -e /usr/share/grafana/data/plugins-bundled/grafana-pyroscope-datasource
RUN test -d /usr/share/grafana/data/plugins-bundled/jaeger && rm -rf /usr/share/grafana/data/plugins-bundled/jaeger && test ! -e /usr/share/grafana/data/plugins-bundled/jaeger
RUN test -d /usr/share/grafana/data/plugins-bundled/loki && rm -rf /usr/share/grafana/data/plugins-bundled/loki && test ! -e /usr/share/grafana/data/plugins-bundled/loki
RUN test -d /usr/share/grafana/data/plugins-bundled/mssql && rm -rf /usr/share/grafana/data/plugins-bundled/mssql && test ! -e /usr/share/grafana/data/plugins-bundled/mssql
RUN test -d /usr/share/grafana/data/plugins-bundled/mysql && rm -rf /usr/share/grafana/data/plugins-bundled/mysql && test ! -e /usr/share/grafana/data/plugins-bundled/mysql
RUN test -d /usr/share/grafana/data/plugins-bundled/opentsdb && rm -rf /usr/share/grafana/data/plugins-bundled/opentsdb && test ! -e /usr/share/grafana/data/plugins-bundled/opentsdb
RUN test -d /usr/share/grafana/data/plugins-bundled/tempo && rm -rf /usr/share/grafana/data/plugins-bundled/tempo && test ! -e /usr/share/grafana/data/plugins-bundled/tempo
ENV GF_PLUGINS_DISABLE_PLUGINS="grafana-postgresql-datasource,grafana-pyroscope-datasource,jaeger,loki,mssql,mysql,opentsdb,tempo"
ENV GF_PLUGINS_PREINSTALL_DISABLED=true
ENV GF_PLUGINS_PREINSTALL_AUTO_UPDATE=false
USER 472
