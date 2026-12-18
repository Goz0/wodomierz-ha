# Wodomierz – dodatek Home Assistant (autor: Krzysztof Woźny, AJU POLAND)
# Tor odbioru jak w programie Wodomierz 1.0 i w dodatku wmbusmeters:
#   librtlsdr  steve-m/librtlsdr (osmocom rtl-sdr 2.0.3)  commit 797f8143266d983c56d8f35d2d442527529dd8a5
#   rtl_wmbus  xaelsouth/rtl-wmbus 1.1.0                    commit 34684e655df70867ac86e799561ec6512c45be0a
FROM ghcr.io/home-assistant/base:latest AS build

RUN apk add --no-cache build-base cmake git libusb-dev linux-headers

ARG LIBRTLSDR_COMMIT=797f8143266d983c56d8f35d2d442527529dd8a5
ARG RTLWMBUS_COMMIT=34684e655df70867ac86e799561ec6512c45be0a

RUN git clone https://github.com/steve-m/librtlsdr.git /src/librtlsdr \
    && cd /src/librtlsdr && git checkout "${LIBRTLSDR_COMMIT}" \
    && mkdir build && cd build \
    && cmake -DCMAKE_BUILD_TYPE=Release -DINSTALL_UDEV_RULES=OFF -DDETACH_KERNEL_DRIVER=ON \
             -DCMAKE_INSTALL_PREFIX=/opt/rtl .. \
    && make -j"$(nproc)" && make install

RUN git clone https://github.com/xaelsouth/rtl-wmbus.git /src/rtl-wmbus \
    && cd /src/rtl-wmbus && git checkout "${RTLWMBUS_COMMIT}" \
    && make release \
    && install -m 0755 build/rtl_wmbus /opt/rtl/bin/rtl_wmbus

FROM ghcr.io/home-assistant/base:latest

RUN apk add --no-cache libusb python3 py3-pip \
    && pip3 install --no-cache-dir --break-system-packages "paho-mqtt>=2.0,<3"

COPY --from=build /opt/rtl /opt/rtl
ENV PATH="/opt/rtl/bin:${PATH}" \
    LD_LIBRARY_PATH="/opt/rtl/lib:/opt/rtl/lib64" \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app

COPY app /app
COPY run.sh /run.sh
RUN chmod a+x /run.sh

LABEL \
    io.hass.name="Wodomierz" \
    io.hass.description="Odczyt wodomierzy W-MBus przez RTL-SDR" \
    io.hass.type="app" \
    io.hass.arch="aarch64|amd64" \
    maintainer="Krzysztof Woźny (AJU POLAND)"

CMD ["/run.sh"]
