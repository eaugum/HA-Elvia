# Elvia for HomeAssistant

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://github.com/hacs/integration)

HomeAssistant-integration for Elvia

## Requirements

- **Metering point id.** (*Målepunkt-ID*, not *Målernummer*) Log into [Elvia](https://www.elvia.no/logg-inn/) and find your ID, or see it printed on your invoice.
- **API-key.** Sign up at [Elvia developer portal](https://developers.elvia.no/), open `Products`, select `Grid Tariff`, enter a subscription name and press `Subscribe`. Your keys are available on `Profile`. See [API-doc](https://assets.ctfassets.net/jbub5thfds15/1mF3J3xVf9400SDuwkChUC/a069a61a0257ba8c950432000bdefef3/Elvia_GridTariffAPI_for_smart_house_purposes_v1_1_20210212.doc.pdf) for more info.
- **Token.** [Read how](https://www.elvia.no/smart-forbruk/api-er-for-smartere-hjem-og-bedrifter/slik-kan-du-ta-i-bruk-metervalue-api/)

## Installation

<details>
   <summary>HACS (Recommended)</summary>

   1. Ensure that [HACS](https://hacs.xyz/) is installed.
   2. Add this repository as a custom repository
   3. Search for and install the "Elvia" integration.
   4. Restart Home Assistant.
   5. Add the `Elvia` integration to HA from the integration-page
</details>

<details>
   <summary>Manual installation</summary>

   1. Download the [source code](https://github.com/eaugum/HA-Elvia/archive/refs/heads/main.zip).
   2. Unpack it and copy the `custom_components/elvia` directory
      into the `custom_components` directory of your Home Assistant
      installation.
   3. Restart Home Assistant.
   4. Add the `Elvia` integration to HA from the integration-page
</details>


## Sensors

### Prices
- **Energy price** (NOK/kWh), with `daily_tariff` (today's prices) as an attribute
- **Fixed price hourly**, **Fixed price level info**, **Fixed price monthly level**
- **Low grid energy price** (binary sensor): on while Elvia marks the price as `CHEAP` (nights and weekends)
- **Next energy price change**: when the energy price changes next, with the new price and level. Looks three days ahead, so it works across weekends.

### Capacity step (effekttrinn)
The monthly fixed price is set by the average of the three highest hours, each on a different day.
- **Average max hours** and **Max hour 1–3** for the current and previous month (1 is the highest)
- **Capacity headroom this hour** (kWh): the most this hour can use without moving you to the next capacity step. Combines Elvia's max hours with the newer meter values. Attributes show the current step, the next threshold and what the next step costs extra per month.

With a power sensor (see below):
- **Consumption this hour** (kWh), measured live from the power sensor
- **Capacity step at risk** (binary sensor): on when the hour, at the current power, will end above the headroom. Use it to pause EV charging or the water heater.

### Cost
- **Grid cost this month** (NOK): energy cost of every metered hour plus the fixed price so far
- **Grid cost forecast this month** (NOK)

Meter values from Elvia lag a couple of hours, so cost and headroom are based on data up to then.

## Options
Under the integration's **Configure** you can choose a power sensor (W or kW), for example from an AMS reader (Tibber Pulse, Futurehome HAN, AMSleser). This enables the live capacity sensors.

## When the API key or token stops working
Home Assistant shows a re-authentication request. Enter a new API key and/or meter value token there; the token is created on Elvia's Min side under *Tilganger*. If only the token fails, the price sensors keep working meanwhile.

## Debugging
If something is not working properly, logs might help with debugging. To turn on debug-logging add this to your `configuration.yaml`
```
logger:
  default: info
  logs:
    custom_components.elvia: debug
```

## API limitations
Limited to 200 calls/hour/user. The integration makes four requests per hour (tariff, prices ahead, max hours, meter values) and retries a failed request after five minutes. Prices are re-evaluated every minute from the fetched data, so a switch to 15-minute prices needs no extra requests.
