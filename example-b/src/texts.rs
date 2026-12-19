//! The toy of example-b (contracts/messages.md, "The toys"): `examples.Shout` upper-cases a text and publishes
//! `examples.TextShouted`, `examples.Reverse` reverses it and publishes `examples.TextReversed`, both keyed by the
//! original text. Every shout also starts the banner saga (`banner.rs`), on its `TextShouted`.

use snodra_messaging::SnodraMessagingBuilder;

use crate::messages::{Reverse, Reversed, Shout, Shouted, TextReversed, TextShouted, now};

/// Upper case as the contracts define it: the ASCII letters `a`-`z` become `A`-`Z`, every other character stays.
pub fn shout(text: &str) -> String {
    text.to_ascii_uppercase()
}

/// The text reversed by Unicode code point (`char`), so multi-byte text survives.
pub fn reverse(text: &str) -> String {
    text.chars().rev().collect()
}

/// The toy's handlers on `builder`.
pub fn register(builder: SnodraMessagingBuilder) -> SnodraMessagingBuilder {
    let (shout_events, reverse_events) = (builder.events(), builder.events());
    builder
        .command_handler::<Shout, _, _>(move |cmd, _ctx| {
            let events = shout_events.clone();
            async move {
                let text = shout(&cmd.text);
                let shouted = TextShouted {
                    text: text.clone(),
                    at: now(),
                };
                events.publish(&shouted, Some(&cmd.text)).await?;
                tracing::info!("shouted {} -> {}", cmd.text, text);
                Ok(Shouted { text })
            }
        })
        .query_handler::<Reverse, _, _>(move |q, _ctx| {
            let events = reverse_events.clone();
            async move {
                let text = reverse(&q.text);
                let reversed = TextReversed {
                    text: text.clone(),
                    at: now(),
                };
                events.publish(&reversed, Some(&q.text)).await?;
                tracing::info!("reversed {} -> {}", q.text, text);
                Ok(Reversed { text })
            }
        })
}

#[cfg(test)]
mod tests {
    use super::{reverse, shout};

    #[test]
    fn shout_upper_cases_the_ascii_letters_only() {
        assert_eq!(shout("ada lovelace-1"), "ADA LOVELACE-1");
        assert_eq!(shout("straße-é"), "STRAßE-é");
    }

    #[test]
    fn reverse_reverses_the_code_points() {
        assert_eq!(reverse("Ada"), "adA");
        assert_eq!(reverse("héllo"), "olléh");
        assert_eq!(reverse(""), "");
    }
}
