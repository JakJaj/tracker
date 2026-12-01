
import streamlit as st
import pandas as pd
import yfinance as yf
import plotly.express as px

st.set_page_config(
    page_title="IUSQ Tracker",
    page_icon="📈",
    layout="wide"
)

st.title(" IUSQ.DE Tracker")
st.caption("Portfolio tracking in PLN")

@st.cache_data(ttl=86400)
def download_daily_data(start_date):

    etf = yf.Ticker("IUSQ.DE").history(
        start=start_date,
        auto_adjust=True
    )

    fx = yf.Ticker("EURPLN=X").history(
        start=start_date,
        auto_adjust=True
    )

    if etf.empty or fx.empty:
        raise ValueError("Could not download market data.")

    etf.index = (
        pd.to_datetime(etf.index)
        .tz_localize(None)
        .normalize()
    )

    fx.index = (
        pd.to_datetime(fx.index)
        .tz_localize(None)
        .normalize()
    )

    market = pd.DataFrame({
        "price_eur": etf["Close"],
        "eurpln": fx["Close"]
    })

    market.index.name = "date"
    market = market.sort_index()

    market["eurpln"] = market["eurpln"].ffill()

    return market.dropna()

@st.cache_data(ttl=3600)
def download_intraday_data():

    etf = yf.Ticker("IUSQ.DE").history(
        period="30d",
        interval="5m",
        auto_adjust=True
    )

    fx = yf.Ticker("EURPLN=X").history(
        period="30d",
        interval="5m",
        auto_adjust=True
    )

    if etf.empty or fx.empty:
        return pd.DataFrame()

    etf.index = pd.to_datetime(etf.index, utc=True)
    fx.index = pd.to_datetime(fx.index, utc=True)

    etf = etf.rename(
        columns={"Close": "price_eur"}
    )

    fx = fx.rename(
        columns={"Close": "eurpln"}
    )

    result = pd.merge_asof(
        etf[["price_eur"]].sort_index(),
        fx[["eurpln"]].sort_index(),
        left_index=True,
        right_index=True,
        direction="nearest",
        tolerance=pd.Timedelta("30min")
    )

    return result.dropna()

def calculate_purchase_cost(row, daily, intraday):

    purchase_date = row["datetime"].normalize()

    purchase_time = row["datetime"]

    if purchase_time.tzinfo is None:
        purchase_time = purchase_time.tz_localize(
            "Europe/Berlin"
        )
    else:
        purchase_time = purchase_time.tz_convert(
            "Europe/Berlin"
        )

    if not intraday.empty:

        purchase_utc = purchase_time.tz_convert("UTC")

        candidates = intraday[
            intraday.index.date == purchase_utc.date()
        ]

        if not candidates.empty:

            differences = abs(
                candidates.index - purchase_utc
            )

            nearest_position = differences.argmin()

            nearest_time = candidates.index[
                nearest_position
            ]

            if differences[nearest_position] <= pd.Timedelta("30min"):

                price = candidates.loc[
                    nearest_time, "price_eur"
                ]

                fx = candidates.loc[
                    nearest_time, "eurpln"
                ]

                return price, fx, "Intraday"

    available = daily[
        daily.index <= purchase_date
    ]

    if available.empty:
        raise ValueError(
            f"No historical prices for {purchase_date.date()}"
        )

    market_day = available.iloc[-1]

    return (
        market_day["price_eur"],
        market_day["eurpln"],
        "Daily close estimate"
    )

st.sidebar.header("Transactions")

uploaded = st.sidebar.file_uploader(
    "Upload investments.csv",
    type=["csv"]
)

if uploaded is None:

    st.info("Upload your purchase history to begin.")

    example = pd.DataFrame({
        "date": [
            "2023-01-15",
            "2023-02-15",
            "2023-03-15"
        ],
        "time": [
            "14:32:00",
            "10:15:00",
            "16:45:00"
        ],
        "shares_bought": [
            4.5231,
            2.1984,
            3.3012
        ]
    })

    st.subheader("CSV template")

    st.dataframe(example)

    st.download_button(
        "Download CSV template",
        example.to_csv(index=False),
        "investments_template.csv",
        "text/csv"
    )

    st.stop()

try:

    purchases = pd.read_csv(uploaded)

    purchases.columns = (
        purchases.columns
        .str.strip()
        .str.lower()
        .str.replace(" ", "_")
    )

    purchases = purchases.rename(columns={
        "purchase_date": "date",
        "buy_date": "date",
        "purchase_time": "time",
        "buy_time": "time",
        "shares": "shares_bought",
        "quantity": "shares_bought",
        "units": "shares_bought"
    })

    required = {
        "date",
        "time",
        "shares_bought"
    }

    missing = required - set(purchases.columns)

    if missing:

        raise ValueError(
            f"Missing columns: {missing}. "
            f"Expected: date, time, shares_bought."
        )

    if purchases.empty:
        raise ValueError("CSV contains no transactions.")

    purchases["datetime"] = pd.to_datetime(
        purchases["date"].astype(str).str.strip()
        + " "
        + purchases["time"].astype(str).str.strip(),
        errors="raise"
    )

    purchases["shares_bought"] = pd.to_numeric(
        purchases["shares_bought"],
        errors="raise"
    )

    if (
        purchases["shares_bought"].isna().any()
        or (purchases["shares_bought"] <= 0).any()
    ):

        raise ValueError(
            "Share quantities must be positive."
        )

    purchases = purchases.sort_values("datetime")

    if purchases["datetime"].max() > pd.Timestamp.now():
        raise ValueError("Future purchase dates are not allowed.")

    with st.spinner("Downloading historical market prices..."):

        daily = download_daily_data(
            purchases["datetime"].min().strftime("%Y-%m-%d")
        )

        intraday = download_intraday_data()

    results = []

    for _, row in purchases.iterrows():

        price, fx, source = calculate_purchase_cost(
            row,
            daily,
            intraday
        )

        cost_eur = row["shares_bought"] * price

        cost_pln = cost_eur * fx

        results.append({
            "price_eur": price,
            "eurpln": fx,
            "cost_eur": cost_eur,
            "cost_pln": cost_pln,
            "price_source": source
        })

    costs = pd.DataFrame(results, index=purchases.index)

    purchases = pd.concat(
        [purchases, costs],
        axis=1
    )

    purchases["date"] = (
        purchases["datetime"].dt.normalize()
    )

    daily_purchases = purchases.groupby("date").agg(
        invested=("cost_pln", "sum"),
        shares=("shares_bought", "sum")
    )

    history = daily.join(
        daily_purchases,
        how="left"
    )

    history[["invested", "shares"]] = (
        history[["invested", "shares"]].fillna(0)
    )

    history["total_invested"] = (
        history["invested"].cumsum()
    )

    history["total_shares"] = (
        history["shares"].cumsum()
    )

    history["value_pln"] = (
        history["total_shares"]
        * history["price_eur"]
        * history["eurpln"]
    )

    history["profit_pln"] = (
        history["value_pln"]
        - history["total_invested"]
    )

    history["return_pct"] = (
        history["profit_pln"]
        / history["total_invested"]
        * 100
    ).where(history["total_invested"] > 0)

    history = history[
        history["total_invested"] > 0
    ]

    if history.empty:
        raise ValueError("No portfolio history available.")

    latest = history.iloc[-1]

    st.subheader("Portfolio overview")

    c1, c2, c3, c4 = st.columns(4)

    c1.metric(
        "Total invested",
        f"{latest['total_invested']:,.2f} PLN"
    )

    c2.metric(
        "Portfolio value",
        f"{latest['value_pln']:,.2f} PLN"
    )

    c3.metric(
        "Profit / Loss",
        f"{latest['profit_pln']:,.2f} PLN",
        f"{latest['return_pct']:.2f}%"
    )

    c4.metric(
        "Total shares",
        f"{latest['total_shares']:,.4f}"
    )

    st.caption(
        f"Latest market data: {history.index[-1].date()}"
    )

    st.subheader("Investment performance")

    period = st.selectbox(
        "Chart period",
        ["1Y", "3Y", "5Y", "All"],
        index=3
    )

    chart_data = history.copy()

    if period != "All":

        years = int(period.replace("Y", ""))

        cutoff = (
            history.index.max()
            - pd.DateOffset(years=years)
        )

        chart_data = history[
            history.index >= cutoff
        ]

    chart = chart_data[
        [
            "total_invested",
            "value_pln",
            "profit_pln"
        ]
    ].rename(columns={
        "total_invested": "Amount invested",
        "value_pln": "Investment value",
        "profit_pln": "Profit / Loss"
    })

    fig = px.line(
        chart,
        x=chart.index,
        y=chart.columns,
        color_discrete_map={
            "Amount invested": "#3498db",
            "Investment value": "#2ecc71",
            "Profit / Loss": "#f39c12"
        }
    )

    fig.update_layout(
        hovermode="x unified",
        yaxis_title="PLN",
        xaxis_title="Date",
        height=600
    )

    st.plotly_chart(
        fig,
        use_container_width=True
    )

    st.subheader("Purchase history")

    st.dataframe(
        purchases[[
            "datetime",
            "shares_bought",
            "price_eur",
            "eurpln",
            "cost_eur",
            "cost_pln",
            "price_source"
        ]].rename(columns={
            "datetime": "Purchase date/time",
            "shares_bought": "Shares",
            "price_eur": "ETF price EUR",
            "eurpln": "EUR/PLN",
            "cost_eur": "Estimated cost EUR",
            "cost_pln": "Estimated cost PLN",
            "price_source": "Price source"
        }),
        use_container_width=True
    )

    st.subheader("Daily portfolio history")

    st.dataframe(
        history[[
            "price_eur",
            "eurpln",
            "total_shares",
            "total_invested",
            "value_pln",
            "profit_pln",
            "return_pct"
        ]].sort_index(ascending=False),
        use_container_width=True
    )

    st.subheader("Export")

    c1, c2 = st.columns(2)

    with c1:

        st.download_button(
            "Download daily history",
            history.to_csv().encode("utf-8"),
            "iusq_daily_history.csv",
            "text/csv"
        )

    with c2:

        st.download_button(
            "Download calculated purchases",
            purchases.to_csv(index=False).encode("utf-8"),
            "iusq_purchases.csv",
            "text/csv"
        )


except Exception as e:

    st.error(f"Something went wrong: {e}")

    st.exception(e)
