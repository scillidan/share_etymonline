# Usage: python file.py <input_file> <output_file>

import sys
import re

def convert(text):
    convert_dict = {
        "<blockquote>": "    ",
        "</blockquote>": "",
        "<br>": r"\n",
        '<span style="color:green;">': "\033[32m",
        '<span style="color: #47A">': "\033[32m",
        "</span>": "\033[0m",
        '<i>': "\033[3m",
        "</i>": "\033[0m",
        "<b>": "\033[1m",
        "</b>": "\033[0m",
        "<strong>": "\033[1m",
        "</strong>": "\033[0m",
        "<hr/>": r"\n",
        "<p>": r"\n",
        "</p>": "",
    }

    for html, ansi in convert_dict.items():
        text = text.replace(html, ansi)

    # Bare or unknown <span>/table tags carry no ANSI equivalent
    text = re.sub(r'<span[^>]*>', '', text)
    
    text = re.sub(r'</?table[^>]*>', r'\n', text)
    text = re.sub(r'</?tr[^>]*>', r'\n', text)
    text = re.sub(r'</?td[^>]*>', ' ', text)

    # Replace an HTML link tag with ANSI-escaped underlined blue text
    def convert_link(match):
        text_inner = match.group(1)
        return f"\033[4;34m{text_inner}\033[0m"

    # Replace all HTML anchor tags with ANSI-escaped text
    text = re.sub(r'<a\s+href="([^"]*)">(.*?)</a>', convert_link, text, flags=re.DOTALL)
    # Strip remaining unmatched tags
    text = re.sub(r'<[^>]+>', '', text)

    return text

def main():
    if len(sys.argv) != 3:
        print(f"Usage: python {sys.argv[0]} <input_file> <output_file>")
        sys.exit(1)
    input_file = sys.argv[1]
    output_file = sys.argv[2]

    with open(input_file, 'r', encoding='utf-8') as f:
        content = f.read()

    result = convert(content)

    with open(output_file, 'w', encoding='utf-8') as f:
        f.write(result)

    print(f"Conversion completed: {input_file} to {output_file}")

if __name__ == '__main__':
    main()