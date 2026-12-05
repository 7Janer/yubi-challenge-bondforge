# Demonstration transcript

The video uses synthesized narration. The values come from packaged receipts and a Chromium capture of the actual workbench.

## 1. The pricing contract

This is BondForge, a high-precision bond pricing engine for the Yubi Engineering Campus Challenge.

The same evaluator powers a web workbench, command line interface and batch API. Each full quote preserves the inputs needed to replay it.

## 2. The long first coupon

Start with a long first coupon. Actual over actual I C M A splits the accrual across two nominal reference periods.

The holiday calendar moves payment to March thirtieth. Contractual accrual still ends on March thirty-first.

## 3. Ex-coupon entitlement

The amortizer settles on December fourth, after the coupon cutoff on December second. Its scheduled coupon is excluded from buyer cash flows.

The two hundred thousand of principal remains payable. Subtracting the detached coupon produces negative accrued interest.

## 4. Curve and demand scenarios

A hundred basis point rise moves clean price from about ninety-nine point eight eight to ninety-seven point three three.

The fitted price elasticity uses seven synthetic pairs of price and quantity. The engine reports fit quality and flags extrapolation.

## 5. Verification and performance

The published Excel case displays ninety-four point six three. Independent annuity and zero-curve calculations matched all three hundred and eighty-four cases.

On the local run, warm and cold pricing produced twelve thousand identical outputs. Separate loopback measurements capture HTTP and full quote costs.

## 6. Replay and batch

Replay reprices the exported inputs, including receipts from the first release. Editing the saved price makes verification fail.

The batch keeps original row order and isolates a mismatched currency. Start the local workbench to reproduce the entire demonstration.
